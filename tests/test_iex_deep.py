"""Tests for the one-symbol DEEP extractor on a hand-built pcapng stream."""

import io
import struct

import pandas as pd

from src.research.course_parser_io import build_bbo
from src.research.iex_deep import ExtractStats, extract_symbol, levels_to_course_like
from src.research.schema import validate_levels, validate_trades

T0 = 1_739_370_600_000_000_000  # 2025-02-12 14:30 UTC in ns


def _shb() -> bytes:
    body = struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1)
    n = 12 + len(body)
    return struct.pack("<II", 0x0A0D0D0A, n) + body + struct.pack("<I", n)


def _idb(tsresol: int = 9) -> bytes:
    opts = struct.pack("<HHB3x", 9, 1, tsresol) + struct.pack("<HH", 0, 0)
    body = struct.pack("<HHI", 1, 0, 65535) + opts
    n = 12 + len(body)
    return struct.pack("<II", 1, n) + body + struct.pack("<I", n)


def _epb(ts_ns: int, data: bytes) -> bytes:
    pad = (-len(data)) % 4
    n = 28 + len(data) + pad + 4
    return (struct.pack("<IIIIIII", 6, n, 0, ts_ns >> 32, ts_ns & 0xFFFFFFFF, len(data), len(data))
            + data + b"\0" * pad + struct.pack("<I", n))


def _segment(first_seq: int, send_ns: int, msgs: list[bytes]) -> bytes:
    payload = b"".join(struct.pack("<H", len(m)) + m for m in msgs)
    hdr = struct.pack("<BBHIIHHqqq", 1, 0, 0x8004, 1, 42, len(payload), len(msgs), 0, first_seq, send_ns)
    return b"\0" * 42 + hdr + payload  # Ethernet + IPv4 + UDP headers (content not read)


def plu(side: bytes, flags: int, ts: int, sym: bytes, size: int, price: int) -> bytes:
    return struct.pack("<cBq8sIq", side, flags, ts, sym.ljust(8), size, price)


def trade(ts: int, sym: bytes, size: int, price: int, tid: int) -> bytes:
    return struct.pack("<cBq8sIqq", b"T", 0, ts, sym.ljust(8), size, price, tid)


def build_stream(n_packets: int = 400) -> tuple[bytes, list[tuple]]:
    out = [_shb(), _idb()]
    expect = []
    seq = 1
    for i in range(n_packets):
        ts = T0 + i * 1000
        msgs = [struct.pack("<cBq", b"S", 0, ts) if False else plu(b"8", 1, ts, b"QQQ", 100, 5_000_000 + i),
                plu(b"8", 0, ts + 1, b"SPY", 100 + i, 6_000_000 + i),
                plu(b"5", 1, ts + 2, b"SPY", 200 + i, 6_000_100 + i)]
        if i % 50 == 0:
            msgs.append(trade(ts + 3, b"SPY", 10, 6_000_000 + i, i))
            msgs.append(trade(ts + 4, b"QQQ", 7, 5_000_000, int.from_bytes(b"SPY     ", "little")))  # stray match
        expect.append((seq + 1, "B", 6_000_000 + i, ts + 1))
        expect.append((seq + 2, "S", 6_000_100 + i, ts + 2))
        out.append(_epb(ts + 500_000, _segment(seq, ts + 400_000, msgs)))
        seq += len(msgs)
    return b"".join(out), expect


def test_extract_symbol_across_chunks():
    data, expect = build_stream()
    st = ExtractStats()
    levels, trades = extract_symbol(io.BytesIO(data).read, "SPY", chunk=5000, stats=st)
    assert validate_levels(levels).ok and validate_trades(trades).ok
    assert list(zip(levels["seq"], levels["side"], levels["price"], levels["ts_exch_ns"])) == expect
    assert len(trades) == 8 and trades["size"].eq(10).all() and trades["trade_id"].tolist() == list(range(0, 400, 50))
    assert st.rejected["type/length"] == 8 and st.no_capture_time == 0 and st.sessions == {42}
    # capture and send times come from the enclosing packet
    first = levels.iloc[0]
    assert first["ts_send_ns"] == T0 + 400_000 and first["ts_capture_ns"] == T0 + 500_000
    assert set(levels["flags"]) == {0, 1}


def test_chunk_size_does_not_matter():
    data, _ = build_stream(120)
    a = extract_symbol(io.BytesIO(data).read, "SPY", chunk=1 << 20)
    b = extract_symbol(io.BytesIO(data).read, "SPY", chunk=4097)
    pd.testing.assert_frame_equal(a[0], b[0])
    pd.testing.assert_frame_equal(a[1], b[1])


def test_bbo_from_extracted_levels():
    data, _ = build_stream(10)
    levels, _ = extract_symbol(io.BytesIO(data).read, "SPY")
    bbo = build_bbo(levels_to_course_like(levels))
    # bid rows are mid-event (flags 0), so the first BBO row appears after the ask update
    assert bbo["bid_px"].iloc[-1] == 6_000_009 and bbo["ask_px"].iloc[0] == 6_000_100


def test_resumable_matches_one_pass(tmp_path):
    """Many tiny segments over several 'calls' give exactly the one-pass result."""
    import gzip
    from src.research.iex_deep import extract_symbol_resumable
    data, _ = build_stream(600)
    gz = tmp_path / "deep.pcap.gz"
    gz.write_bytes(gzip.compress(data))
    lv0, tr0 = extract_symbol(io.BytesIO(data).read, "SPY")
    out, calls = None, 0
    while out is None:
        out = extract_symbol_resumable(gz, "SPY", tmp_path / "cache", segment=9_973, max_segments=4,
                                       threads=1, log=lambda *a: None)
        calls += 1
    lv1, tr1, st = out
    assert calls > 3
    pd.testing.assert_frame_equal(lv0, lv1)
    pd.testing.assert_frame_equal(tr0, tr1)
    assert st.no_capture_time == 0
