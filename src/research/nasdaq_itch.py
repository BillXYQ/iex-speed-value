"""Fast one-symbol extractor and book builder for NASDAQ TotalView-ITCH 5.0 captures.

LICENSED DATA: NASDAQ data may only be used locally. Everything this module reads or
writes stays on the machine where the raw files are; never commit or upload its
output (see CLAUDE.md).

Every ITCH 5.0 message carries a 2-byte Stock Locate code right after its type byte,
so one symbol's messages can be found without walking every packet: search the
decompressed stream for the locate bytes, then keep a hit only if the byte before
it is a known message type, the 2-byte length in front of that matches the type's
length (MoldUDP64 frames each message as u16 length + message), and walking the
enclosing MoldUDP64 packet from its header (found by its 10-byte session id) lands
exactly on that message. The type/length test alone lets through a few hundred
look-alike byte runs inside other messages per day; the packet walk removes them.
For Add and Trade messages the stock field must also match. Order Executed / Cancel / Delete / Replace
messages are matched the same way, which is what makes a full order book possible.

ITCH fields are big-endian; timestamps are ns since midnight US Eastern; prices are
u32 with 4 implied decimals (same scale as schema.PRICE_SCALE).
"""

from __future__ import annotations

import heapq
import re
import struct
from collections import Counter
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

# type -> message length (without the u16 length prefix)
MSG_LEN = {b"A": 36, b"F": 40, b"E": 31, b"C": 36, b"X": 23, b"D": 19, b"U": 35, b"P": 44, b"Q": 40}
DIRECTORY_LEN = 39  # 'R' stock directory
OPEN_NS, CLOSE_NS = (9 * 3600 + 30 * 60) * 10**9, 16 * 3600 * 10**9  # since midnight New York
EVENT_FIELDS = ["kind", "ts", "ref", "ref2", "side", "shares", "price", "match", "printable"]
SUBCHUNK = 1 << 18  # events converted to Python objects at a time in the book builder
HEAP_SLACK = 4096   # stale heap entries allowed before the price heaps are rebuilt
BACK = 9216    # bytes kept before the first unhandled byte when chunks are joined (> one packet)
MOLD_HDR = 20  # session 10s, sequence u64, message count u16
TAIL = 64      # unhandled bytes held back at the end of a chunk (longest message is 44)


@dataclass
class ScanStats:
    hits: int = 0
    kept: Counter = field(default_factory=Counter)
    rejected: int = 0

    def merge(self, other: "ScanStats") -> None:
        self.hits += other.hits
        self.kept.update(other.kept)
        self.rejected += other.rejected


def find_locate(buf: bytes, symbol: str) -> int | None:
    """Stock locate of `symbol` from its Stock Directory ('R') message, if in `buf`."""
    sym = symbol.encode().ljust(8)
    for m in re.finditer(re.escape(sym), buf):
        s = m.start()
        if s >= 13 and buf[s - 13:s - 11] == struct.pack(">H", DIRECTORY_LEN) and buf[s - 11:s - 10] == b"R":
            return struct.unpack_from(">H", buf, s - 10)[0]
    return None


def detect_session(buf: bytes) -> bytes:
    """MoldUDP64 session id from the first packet of a classic pcap stream."""
    magic = buf[:4]
    if magic in (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1"):
        incl = struct.unpack_from("<I", buf, 24 + 8)[0]
    elif magic in (b"\xa1\xb2\xc3\xd4", b"\xa1\xb2\x3c\x4d"):
        incl = struct.unpack_from(">I", buf, 24 + 8)[0]
    else:
        raise ValueError("not a classic pcap stream")
    pkt = buf[40:40 + incl]
    off = 12
    while pkt[off:off + 2] in (b"\x81\x00", b"\x88\xa8"):  # VLAN tags
        off += 4
    if pkt[off:off + 2] != b"\x08\x00":
        raise ValueError("first packet is not IPv4")
    off += 2
    off += (pkt[off] & 0x0F) * 4 + 8  # IPv4 header + UDP header
    session = pkt[off:off + 10]
    if len(session) != 10 or not all(32 <= c < 127 for c in session):
        raise ValueError(f"unexpected MoldUDP64 session id {session!r}")
    return session


def _in_packet(buf: bytes, msg_len_pos: int, session: bytes) -> bool:
    """Is there a MoldUDP64 packet whose message list has an entry starting at msg_len_pos?"""
    end = msg_len_pos
    lo = max(0, msg_len_pos - BACK + 16)
    while True:
        h = buf.rfind(session, lo, end)
        if h < 0 or h + MOLD_HDR > len(buf):
            return False
        count = struct.unpack_from(">H", buf, h + 18)[0]
        p = h + MOLD_HDR
        if count != 0xFFFF:
            for _ in range(count):
                if p == msg_len_pos:
                    return True
                if p > msg_len_pos or p + 2 > len(buf):
                    break
                p += 2 + struct.unpack_from(">H", buf, p)[0]
        end = h  # a stray copy of the session bytes; look further back


def scan(read, locate: int, symbol: str = "SPY", chunk: int = 64 << 20,
         stats: ScanStats | None = None) -> dict[str, np.ndarray]:
    """All order-book and trade messages of one stock locate, in stream order.
    `read(n)` returns up to n decompressed bytes (b"" at the end)."""
    st = stats if stats is not None else ScanStats()
    loc = struct.pack(">H", locate)
    sym = symbol.encode().ljust(8)
    pat = re.compile(re.escape(loc))
    rows: list[tuple] = []
    buf, start, eof = read(chunk), 0, False
    session = detect_session(buf)
    while True:
        limit = len(buf) if eof else len(buf) - TAIL
        for m in pat.finditer(buf, start, max(limit, start) + len(loc)):
            s = m.start()
            if s >= limit:
                break
            st.hits += 1
            t = buf[s - 1:s]
            n = MSG_LEN.get(t)
            if (n is None or s < 3 or buf[s - 3:s - 1] != struct.pack(">H", n) or s - 1 + n > len(buf)
                    or not _in_packet(buf, s - 3, session)):
                st.rejected += 1
                continue
            msg = s - 1
            ts = int.from_bytes(buf[msg + 5:msg + 11], "big")
            if t in (b"A", b"F"):
                ref, side, sh, stock, px = struct.unpack_from(">QcI8sI", buf, msg + 11)
                if stock != sym:
                    st.rejected += 1
                    continue
                rows.append((ord("A"), ts, ref, 0, side[0], sh, px, 0, 0))
            elif t == b"E":
                ref, sh, match = struct.unpack_from(">QIQ", buf, msg + 11)
                rows.append((ord("E"), ts, ref, 0, 0, sh, 0, match, ord("Y")))
            elif t == b"C":
                ref, sh, match, printable, px = struct.unpack_from(">QIQcI", buf, msg + 11)
                rows.append((ord("C"), ts, ref, 0, 0, sh, px, match, printable[0]))
            elif t == b"X":
                ref, sh = struct.unpack_from(">QI", buf, msg + 11)
                rows.append((ord("X"), ts, ref, 0, 0, sh, 0, 0, 0))
            elif t == b"D":
                ref = struct.unpack_from(">Q", buf, msg + 11)[0]
                rows.append((ord("D"), ts, ref, 0, 0, 0, 0, 0, 0))
            elif t == b"U":
                ref, ref2, sh, px = struct.unpack_from(">QQII", buf, msg + 11)
                rows.append((ord("U"), ts, ref, ref2, 0, sh, px, 0, 0))
            elif t == b"P":
                ref, side, sh, stock, px, match = struct.unpack_from(">QcI8sIQ", buf, msg + 11)
                if stock != sym:
                    st.rejected += 1
                    continue
                rows.append((ord("P"), ts, ref, 0, side[0], sh, px, match, ord("Y")))
            else:  # Q cross trade: shares is u64
                sh, stock, px, match = struct.unpack_from(">Q8sIQ", buf, msg + 11)
                if stock != sym:
                    st.rejected += 1
                    continue
                rows.append((ord("Q"), ts, 0, 0, 0, sh, px, match, ord("Y")))
            st.kept[t.decode()] += 1
        if eof:
            break
        nxt = read(chunk)
        if not nxt:
            eof = True
        if limit > start:
            cut = max(limit - BACK, 0)
            buf, start = buf[cut:] + nxt, limit - cut
        else:
            buf += nxt
    cols = list(zip(*rows)) if rows else [[] for _ in EVENT_FIELDS]
    return {f: np.array(c, dtype="int64") for f, c in zip(EVENT_FIELDS, cols)}


def concat_events(parts: list[dict[str, np.ndarray]]) -> dict[str, np.ndarray]:
    return {f: np.concatenate([p[f] for p in parts]) if parts else np.array([], "int64") for f in EVENT_FIELDS}


@dataclass
class BookStats:
    events: Counter = field(default_factory=Counter)
    unknown_ref: int = 0
    duplicate_add: int = 0
    over_execution: int = 0
    empty_trades: int = 0
    executions: int = 0
    exec_not_at_best: int = 0          # E messages whose order was not at the top of its side
    exec_not_at_best_regular: int = 0  # the same, 09:30-16:00 New York only
    open_orders_at_end: int = 0
    bbo_rows: int = 0
    crossed_rows: int = 0
    locked_rows: int = 0

    def __str__(self) -> str:
        return (f"events {dict(self.events)}; unknown order refs {self.unknown_ref:,}; duplicate adds "
                f"{self.duplicate_add:,}; executions/cancels larger than the order {self.over_execution:,}; "
                f"zero-share/zero-price trade messages {self.empty_trades:,}; executions not at the best price "
                f"{self.exec_not_at_best:,} of {self.executions:,} ({self.exec_not_at_best_regular:,} in regular hours); "
                f"open orders at end {self.open_orders_at_end:,}; bbo rows {self.bbo_rows:,} "
                f"(crossed {self.crossed_rows:,}, locked {self.locked_rows:,})")


def _events_iter(parts):
    """Yield (event tuple, next timestamp or None) over per-file event dicts in stream
    order. A part may be a dict or a zero-argument function that loads one, so a big
    day is read one file at a time (a whole day as Python lists does not fit in a few
    GB of memory); only the current and the next part are held."""
    def load(p):
        return p() if callable(p) else p

    it = iter(parts)
    cur = None
    for p in it:  # first non-empty part
        cur = load(p)
        if len(cur["kind"]):
            break
    else:
        return
    while cur is not None:
        nxt = None
        for p in it:
            q = load(p)
            if len(q["kind"]):
                nxt = q
                break
        nxt_first = int(nxt["ts"][0]) if nxt is not None else None
        n = len(cur["kind"])
        for lo in range(0, n, SUBCHUNK):  # convert to Python objects a slice at a time
            hi = min(lo + SUBCHUNK, n)
            cols = [cur[f][lo:hi].tolist() for f in EVENT_FIELDS]
            ts = cols[1]
            after = int(cur["ts"][hi]) if hi < n else nxt_first
            m = hi - lo
            for i, row in enumerate(zip(*cols)):
                yield row, (ts[i + 1] if i + 1 < m else after)
            del cols, ts
        cur = nxt


def build_book(ev, midnight_ns: int, symbol: str = "SPY",
               stats: BookStats | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Replay the events into an order book. Returns (bbo, trades).

    `ev` is one event dict (from `scan`) or a list of them in stream order (dicts or
    zero-argument functions that load one).
    One bbo row per nanosecond timestamp at which the best bid/ask (price or size)
    ends up different from the previous row: messages that share a timestamp (e.g.
    the executions of one sweep) are treated as one event, like DEEP's event flag.
    `seq` is the index of the last message of that event in the day's SPY stream.
    """
    from array import array

    st = stats if stats is not None else BookStats()
    parts = ev if isinstance(ev, list) else [ev]
    orders: dict[int, list] = {}               # ref -> [is_bid, price, shares]
    levels = ({}, {})                          # (asks, bids): price -> shares
    heaps: tuple[list, list] = ([], [])        # asks: +price, bids: -price (lazy)

    def add(is_bid: bool, px: int, sh: int) -> None:
        lv = levels[is_bid]
        if px not in lv:
            lv[px] = 0
            heapq.heappush(heaps[is_bid], -px if is_bid else px)
        lv[px] += sh

    def remove(is_bid: bool, px: int, sh: int) -> None:
        lv = levels[is_bid]
        left = lv[px] - sh
        if left > 0:
            lv[px] = left
        else:
            del lv[px]

    def best(is_bid: bool) -> tuple[int, int]:
        h, lv = heaps[is_bid], levels[is_bid]
        if len(h) > 4 * len(lv) + HEAP_SLACK:  # drop stale entries of removed levels now and then
            h[:] = [-p if is_bid else p for p in lv]
            heapq.heapify(h)
        while h:
            px = -h[0] if is_bid else h[0]
            if px in lv:
                return px, lv[px]
            heapq.heappop(h)
        return -1, 0  # -1 = empty side

    b_ts, b_seq, b_bp, b_bs, b_ap, b_as = (array("q") for _ in range(6))
    t_ts, t_px, t_sz, t_match = (array("q") for _ in range(4))
    t_kind: list[str] = []
    last_state = (-1, 0, -1, 0)
    counts = Counter()
    i = -1
    for (k, t, r, r2, sd, sh, px, mt, pr), nxt in _events_iter(parts):
        i += 1
        counts[k] += 1
        if k == 65:  # A
            if r in orders:
                st.duplicate_add += 1
            is_bid = sd == 66
            orders[r] = [is_bid, px, sh]
            add(is_bid, px, sh)
        elif k == 69 or k == 67 or k == 88:  # E, C, X
            o = orders.get(r)
            if o is None:
                st.unknown_ref += 1
            else:
                if k == 69:  # price-time priority: an executed displayed order must be at the top
                    st.executions += 1
                    if best(o[0])[0] != o[1]:
                        st.exec_not_at_best += 1
                        if OPEN_NS <= t < CLOSE_NS:
                            st.exec_not_at_best_regular += 1
                q = sh
                if q > o[2]:
                    st.over_execution += 1
                    q = o[2]
                remove(o[0], o[1], q)
                o[2] -= q
                if o[2] == 0:
                    del orders[r]
                if k == 69 or (k == 67 and pr == 89):
                    t_ts.append(t); t_px.append(o[1] if k == 69 else px); t_sz.append(sh)
                    t_match.append(mt); t_kind.append(chr(k))
        elif k == 68:  # D
            o = orders.pop(r, None)
            if o is None:
                st.unknown_ref += 1
            else:
                remove(o[0], o[1], o[2])
        elif k == 85:  # U
            o = orders.pop(r, None)
            if o is None:
                st.unknown_ref += 1
            else:
                remove(o[0], o[1], o[2])
                orders[r2] = [o[0], px, sh]
                add(o[0], px, sh)
        elif sh > 0 and px > 0:  # P, Q: trades that do not touch the displayed book
            t_ts.append(t); t_px.append(px); t_sz.append(sh); t_match.append(mt); t_kind.append(chr(k))
        else:  # e.g. a cross message reporting no shares crossed
            st.empty_trades += 1
        if nxt == t:  # wait for the last message with this timestamp
            continue
        state = (*best(True), *best(False))
        if state != last_state:
            b_ts.append(t); b_seq.append(i)
            b_bp.append(state[0]); b_bs.append(state[1]); b_ap.append(state[2]); b_as.append(state[3])
            last_state = state
    st.events.update({chr(k): v for k, v in counts.items()})
    st.open_orders_at_end = len(orders)

    def px_col(a):
        v = np.frombuffer(a, dtype="int64") if len(a) else np.array([], "int64")
        return pd.arrays.IntegerArray(np.where(v < 0, 0, v), mask=v < 0)  # -1 = empty side -> null

    def col(a):  # a view on the array's buffer, no copy (the arrays are not appended to any more)
        return np.frombuffer(a, dtype="int64") if len(a) else np.array([], "int64")

    nrow = len(b_ts)
    bbo = pd.DataFrame({
        "ts_exch_ns": col(b_ts) + midnight_ns,
        "ts_capture_ns": pd.array([pd.NA] * nrow, dtype="Int64"),
        "venue": np.full(nrow, "NASDAQ", dtype=object),
        "symbol": np.full(nrow, symbol, dtype=object),
        "bid_px": px_col(b_bp), "bid_sz": col(b_bs),
        "ask_px": px_col(b_ap), "ask_sz": col(b_as),
        "seq": col(b_seq),
    })
    both = bbo["bid_px"].notna() & bbo["ask_px"].notna()
    st.bbo_rows = nrow
    st.crossed_rows = int((both & (bbo["bid_px"] > bbo["ask_px"])).sum())
    st.locked_rows = int((both & (bbo["bid_px"] == bbo["ask_px"])).sum())

    nt = len(t_ts)
    trades_df = pd.DataFrame({
        "ts_exch_ns": col(t_ts) + midnight_ns,
        "ts_capture_ns": pd.array([pd.NA] * nt, dtype="Int64"),
        "ts_send_ns": pd.array([pd.NA] * nt, dtype="Int64"),
        "venue": np.full(nt, "NASDAQ", dtype=object),
        "symbol": np.full(nt, symbol, dtype=object),
        "price": col(t_px), "size": col(t_sz),
        "trade_id": pd.array(col(t_match), dtype="Int64"),
        "sale_flags": pd.array([pd.NA] * nt, dtype="Int64"),
        "seq": np.arange(nt, dtype="int64"),
        "message_type": np.array(t_kind, dtype=object),
    })
    return bbo, trades_df
