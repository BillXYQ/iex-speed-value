"""Fast one-symbol extractor for IEX DEEP 1.0 pcap(ng) captures.

Stop-gap and cross-check for the research side until Aditi's DEEP decoder exists.
Walking every packet of a full-day DEEP capture in Python is slow, so this module
decompresses with `rapidgzip` (parallel gzip) and only decodes messages whose
8-byte symbol field matches, e.g. b"SPY     ". For each hit it walks back to the
enclosing IEX-TP segment header (send time, first message sequence number) and the
pcapng Enhanced Packet Block (capture time), and checks that the message really
starts on a message boundary of that segment, so stray byte matches are dropped.

Unlike the course parser, it keeps each message's own event timestamp.

IEX-TP v1 header (40 bytes, little-endian): version u8 = 1, reserved u8, protocol
id u16 (0x8004 = DEEP), channel u32, session u32, payload length u16, message count
u16, stream offset i64, first message seq i64, send time i64 (ns). Each message is
a u16 length followed by the message. Symbol-bearing DEEP messages share the layout
type u8, flags u8, timestamp i64 (ns), symbol 8s, ... (DEEP spec v1.0x).
A match inside a longer symbol (e.g. "GSPY") is one byte off, so its length check
always fails and it is counted as rejected, never decoded.
"""

from __future__ import annotations

import re
import struct
from collections import Counter
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

IEXTP_HDR = struct.Struct("<BBHIIHHqqq")  # 40 bytes
IEXTP_LEN = IEXTP_HDR.size
DEEP_PROTOCOL = 0x8004
HDR_MAGIC = b"\x01\x00\x04\x80"  # version 1, reserved 0, protocol 0x8004
EPB_TYPE = 6
EPB_HDR = struct.Struct("<IIIIIII")  # type, total len, interface, ts hi, ts lo, cap len, orig len
EPB_LEN = EPB_HDR.size

# message type -> expected length (bytes, excluding the u16 length prefix)
MSG_LEN = {
    b"8": 30, b"5": 30,          # price level update, buy / sell
    b"T": 38, b"B": 38,          # trade report, trade break
    b"X": 26,                    # official price
    b"D": 31,                    # security directory
    b"H": 22,                    # trading status
    b"O": 18,                    # operational halt status
    b"P": 19,                    # short sale price test status
    b"E": 18,                    # security event
    b"A": 80,                    # auction information
    b"I": 18,                    # retail liquidity indicator (seen in 2025 DEEP files)
}
PLU = struct.Struct("<BBq8sIq")       # type, flags, ts, symbol, size, price
TRADE = struct.Struct("<BBq8sIqq")    # type, sale flags, ts, symbol, size, price, trade id
TAIL = 1 << 14                        # unprocessed bytes held back at the end of each chunk
BACK = 1 << 12                        # context kept before them (segment + packet headers)


@dataclass
class ExtractStats:
    hits: int = 0
    decoded: Counter = field(default_factory=Counter)
    rejected: Counter = field(default_factory=Counter)
    no_capture_time: int = 0
    sessions: set = field(default_factory=set)
    duplicates_dropped: int = 0

    def __str__(self) -> str:
        return (f"symbol hits {self.hits:,}; decoded {dict(self.decoded)}; rejected {dict(self.rejected)}; "
                f"no capture time {self.no_capture_time:,}; sessions {sorted(self.sessions)}; "
                f"duplicate seq dropped {self.duplicates_dropped:,}")


def _pcapng_interfaces(head: bytes) -> tuple[dict[int, int], int]:
    """Walk the first pcapng blocks: {interface id: ns per tick} and the offset of the
    first packet block. if_tsresol (option 9): high bit 0 -> 10^-v s, 1 -> 2^-v s."""
    if head[:4] != b"\x0a\x0d\x0d\x0a":
        raise ValueError("not a pcapng file (classic pcap is not supported here)")
    if head[8:12] != b"\x4d\x3c\x2b\x1a":
        raise ValueError("big-endian pcapng is not supported")
    res: dict[int, int] = {}
    pos = 0
    while pos + 12 <= len(head):
        btype, blen = struct.unpack_from("<II", head, pos)
        if btype == 1:  # interface description block
            tsres_ns = 1000  # default: microseconds
            opt = pos + 16
            end = pos + blen - 4
            while opt + 4 <= end:
                code, olen = struct.unpack_from("<HH", head, opt)
                if code == 0:
                    break
                if code == 9 and olen == 1:
                    v = head[opt + 4]
                    if v & 0x80:
                        raise ValueError("power-of-two timestamp resolution not supported")
                    if v > 9:
                        raise ValueError(f"timestamp resolution 10^-{v} s is finer than 1 ns")
                    tsres_ns = 10 ** (9 - v)
                opt += 4 + ((olen + 3) & ~3)
            res[len(res)] = tsres_ns
        elif btype in (EPB_TYPE, 3, 2):
            return res, pos
        pos += blen
    raise ValueError("no packet block found in the first bytes of the file")


def _segment_for(buf: bytes, hit_msg: int) -> tuple[int, int] | None:
    """(segment header position, message index) of the message starting at hit_msg,
    or None if no IEX-TP segment in reach has a message boundary there."""
    lo = max(0, hit_msg - 1600)
    end = hit_msg
    while True:
        h = buf.rfind(HDR_MAGIC, lo, end)
        if h < 0:
            return None
        if h + IEXTP_LEN <= len(buf):
            _, _, _, _, _, plen, count, _, _, _ = IEXTP_HDR.unpack_from(buf, h)
            p = h + IEXTP_LEN
            stop = min(p + plen, len(buf))
            for k in range(count):
                if p == hit_msg:
                    return h, k
                if p > hit_msg or p + 2 > stop:
                    break
                p += 2 + struct.unpack_from("<H", buf, p)[0]
        end = h  # look further back (a stray magic inside a payload)


def _capture_ns(buf: bytes, h: int, pkt_offset: int, tsres: dict[int, int]) -> int | None:
    e = h - pkt_offset - EPB_LEN
    if e < 0:
        return None
    btype, _, iface, hi, lo, _, _ = EPB_HDR.unpack_from(buf, e)
    if btype != EPB_TYPE or iface not in tsres:
        return None
    return ((hi << 32) | lo) * tsres[iface]


def _packet_offset(buf: bytes, first_block: int) -> int:
    """Bytes from the start of packet data to the IEX-TP header (Ethernet + IP + UDP),
    taken from the first packet block that carries a DEEP header."""
    pos = first_block
    for _ in range(10_000):
        if pos + 8 > len(buf):
            break
        btype, blen = struct.unpack_from("<II", buf, pos)
        if btype == EPB_TYPE:
            caplen = struct.unpack_from("<I", buf, pos + 20)[0]
            data = buf[pos + EPB_LEN: pos + EPB_LEN + caplen]
            k = data.find(HDR_MAGIC)
            if k >= 0:
                return k
        pos += blen
    raise ValueError("no DEEP packet in the first blocks")


def extract_symbol(read, symbol: str = "SPY", chunk: int = 64 << 20,
                   stats: ExtractStats | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Decode one symbol's price level updates and trade reports from a DEEP pcapng
    stream. `read(n)` returns up to n decompressed bytes (b"" at the end).

    Returns (levels, trades) in the proposed `levels` / `trades` formats
    (schema.LEVEL_COLUMNS / TRADE_COLUMNS), sorted by feed sequence number.
    """
    st = stats if stats is not None else ExtractStats()
    sym = symbol.encode().ljust(8)
    pat = re.compile(re.escape(sym))
    buf = read(chunk)
    tsres, first_block = _pcapng_interfaces(buf)
    pkt_off = _packet_offset(buf, first_block)
    lv: list[tuple] = []
    tr: list[tuple] = []
    eof = False
    start = 0  # hits before `start` were handled in the previous round
    while True:
        limit = len(buf) if eof else len(buf) - TAIL
        for m in pat.finditer(buf, start, max(limit, start) + 8):
            s = m.start()
            if s >= limit:
                break
            st.hits += 1
            msg = s - 10  # symbol sits after type, flags, timestamp
            if msg < 2:
                st.rejected["start"] += 1
                continue
            mtype = buf[msg:msg + 1]
            mlen = struct.unpack_from("<H", buf, msg - 2)[0]
            if MSG_LEN.get(mtype) != mlen or msg + mlen > len(buf):
                st.rejected["type/length"] += 1
                continue
            seg = _segment_for(buf, msg - 2)
            if seg is None:
                st.rejected["no segment"] += 1
                continue
            h, k = seg
            _, _, _, _, session, _, _, _, first_seq, send_ns = IEXTP_HDR.unpack_from(buf, h)
            st.sessions.add(session)
            cap = _capture_ns(buf, h, pkt_off, tsres)
            if cap is None:
                st.no_capture_time += 1
            seq = first_seq + k
            if mtype in (b"8", b"5"):
                _, flags, ts, _, size, price = PLU.unpack_from(buf, msg)
                lv.append((ts, cap, send_ns, "B" if mtype == b"8" else "S", price, size, flags, seq,
                           mtype.decode()))
            elif mtype in (b"T", b"B"):
                _, flags, ts, _, size, price, tid = TRADE.unpack_from(buf, msg)
                tr.append((ts, cap, send_ns, price, size, tid, flags, seq, mtype.decode()))
            st.decoded[mtype.decode()] += 1
        if eof:
            break
        nxt = read(chunk)
        if not nxt:
            eof = True
        if limit > start:  # keep BACK bytes of context before the first unhandled byte
            cut = max(limit - BACK, 0)
            buf, start = buf[cut:] + nxt, limit - cut
        else:
            buf += nxt
    return _frames(lv, tr, symbol, st)


def _frames(lv, tr, symbol, st) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build typed tables column by column from the tuples. Never via a generic
    DataFrame constructor: a None in an int column would turn ns into float64."""
    from .schema import LEVEL_COLUMNS, TRADE_COLUMNS

    def build(rows, cols, spec):
        raw = dict(zip(cols, map(list, zip(*rows)))) if rows else {c: [] for c in cols}
        n = len(rows)
        data = {}
        for c, (dtype, _) in spec.items():
            if c == "venue":
                data[c] = np.full(n, "IEX", dtype=object)
            elif c == "symbol":
                data[c] = np.full(n, symbol, dtype=object)
            elif dtype == "Int64":
                data[c] = pd.array([pd.NA if v is None else v for v in raw[c]], dtype="Int64")
            elif dtype == "int64":
                data[c] = np.array(raw[c], dtype="int64")
            else:
                data[c] = np.array(raw[c], dtype=object)
        out = pd.DataFrame(data)
        n0 = len(out)
        out = out.drop_duplicates("seq", keep="first").sort_values("seq", kind="stable").reset_index(drop=True)
        st.duplicates_dropped += n0 - len(out)
        return out

    levels = build(lv, ["ts_exch_ns", "ts_capture_ns", "ts_send_ns", "side", "price", "size", "flags", "seq",
                        "message_type"], LEVEL_COLUMNS)
    trades = build(tr, ["ts_exch_ns", "ts_capture_ns", "ts_send_ns", "price", "size", "trade_id", "sale_flags",
                        "seq", "message_type"], TRADE_COLUMNS)
    return levels, trades


def levels_to_course_like(levels: pd.DataFrame) -> pd.DataFrame:
    """Adapter so course_parser_io.build_bbo can rebuild a BBO from extracted levels
    (it expects ts_exch_ns, ts_capture_ns, seq, side, price, size, is_partial)."""
    return pd.DataFrame({
        "ts_exch_ns": levels["ts_exch_ns"].astype("int64"),
        "ts_capture_ns": levels["ts_capture_ns"],
        "seq": levels["seq"].astype("int64"),
        "side": levels["side"],
        "price": levels["price"].astype("int64"),
        "size": levels["size"].astype("int64"),
        "is_partial": (levels["flags"].astype("int64") & 1) == 0,
    })
