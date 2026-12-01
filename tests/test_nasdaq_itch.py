"""Tests for the one-symbol ITCH extractor and book builder on a hand-built stream."""

import io
import struct

import numpy as np
import pandas as pd

from src.research.nasdaq_itch import BookStats, ScanStats, build_book, concat_events, find_locate, scan
from src.research.schema import validate_bbo, validate_trades

SPY, OTHER = 9411, 1234
MIDNIGHT = 1_739_336_400_000_000_000  # 2025-02-12 00:00 New York in ns


def _ts(t: int) -> bytes:
    return t.to_bytes(6, "big")


def add(loc, t, ref, side, sh, px, stock=b"SPY"):
    return struct.pack(">cHH6sQcI8sI", b"A", loc, 0, _ts(t), ref, side, sh, stock.ljust(8), px)


def execd(loc, t, ref, sh, match):
    return struct.pack(">cHH6sQIQ", b"E", loc, 0, _ts(t), ref, sh, match)


def exec_px(loc, t, ref, sh, match, px):
    return struct.pack(">cHH6sQIQcI", b"C", loc, 0, _ts(t), ref, sh, match, b"Y", px)


def cancel(loc, t, ref, sh):
    return struct.pack(">cHH6sQI", b"X", loc, 0, _ts(t), ref, sh)


def delete(loc, t, ref):
    return struct.pack(">cHH6sQ", b"D", loc, 0, _ts(t), ref)


def replace(loc, t, ref, ref2, sh, px):
    return struct.pack(">cHH6sQQII", b"U", loc, 0, _ts(t), ref, ref2, sh, px)


def trade(loc, t, sh, px, match):
    return struct.pack(">cHH6sQcI8sIQ", b"P", loc, 0, _ts(t), 0, b"B", sh, b"SPY".ljust(8), px, match)


def directory(loc, t, stock=b"SPY"):
    return b"R" + struct.pack(">HH6s8s", loc, 0, _ts(t), stock.ljust(8)) + b"\0" * 20


def packet(msgs, seq):
    mold = b"0000010598" + struct.pack(">QH", seq, len(msgs)) + b"".join(struct.pack(">H", len(m)) + m for m in msgs)
    eth = b"\1" * 12 + b"\x81\x00\x00\x8d" + b"\x08\x00"
    ip = b"\x45" + b"\0" * 19
    body = eth + ip + b"\0" * 8 + mold  # Ethernet + VLAN + IPv4 + UDP
    return struct.pack("<IIII", 0, 0, len(body), len(body)) + body


H = 3_600_000_000_000
T = [10 * H + k * 1_000 for k in range(10)]


def stream() -> bytes:
    pk = [
        [directory(OTHER, T[0], b"QQQ"), directory(SPY, T[0])],
        [add(SPY, T[1], 1, b"B", 100, 5_000_000), add(SPY, T[1], 2, b"S", 200, 5_000_200),
         add(OTHER, T[1], 1, b"S", 999, 4_000_000, b"QQQ")],
        [add(SPY, T[2], 3, b"B", 50, 5_000_100)],
        [execd(SPY, T[3], 3, 50, 7), execd(OTHER, T[3], 1, 999, 8)],
        [replace(SPY, T[4], 2, 4, 300, 5_000_300)],
        [cancel(SPY, T[5], 1, 40), b"\x00\x05Z" + struct.pack(">H", SPY) + b"zz",  # stray locate bytes
         # a look-alike inside another message: right length, type and locate, but not a message start
         struct.pack(">cHH6sQ", b"D", OTHER, 0, _ts(T[5]), 0) + struct.pack(">H", 19) + b"D" + struct.pack(">H", SPY)],
        [exec_px(SPY, T[6], 4, 100, 9, 5_000_250)],
        [trade(SPY, T[7], 10, 5_000_150, 10)],
        [delete(SPY, T[8], 1)],
    ]
    return b"\xd4\xc3\xb2\xa1" + b"\0" * 20 + b"".join(packet(m, 100 + i) for i, m in enumerate(pk))


def test_find_locate():
    assert find_locate(stream(), "SPY") == SPY and find_locate(stream(), "QQQ") == OTHER


def test_book_and_trades():
    st = ScanStats()
    ev = scan(io.BytesIO(stream()).read, SPY, stats=st)
    assert dict(st.kept) == {"A": 3, "E": 1, "U": 1, "X": 1, "C": 1, "P": 1, "D": 1}
    bs = BookStats()
    bbo, trades = build_book(ev, MIDNIGHT, stats=bs)
    assert validate_bbo(bbo).ok and validate_trades(trades).ok
    def v(x):
        return None if x is pd.NA else int(x)
    got = [(int(r.ts_exch_ns) - MIDNIGHT, v(r.bid_px), int(r.bid_sz), v(r.ask_px), int(r.ask_sz))
           for r in bbo.itertuples()]
    assert got == [
        (T[1], 5_000_000, 100, 5_000_200, 200),
        (T[2], 5_000_100, 50, 5_000_200, 200),
        (T[3], 5_000_000, 100, 5_000_200, 200),
        (T[4], 5_000_000, 100, 5_000_300, 300),
        (T[5], 5_000_000, 60, 5_000_300, 300),
        (T[6], 5_000_000, 60, 5_000_300, 200),
        (T[8], None, 0, 5_000_300, 200),
    ]
    assert trades[["price", "size"]].values.tolist() == [[5_000_100, 50], [5_000_250, 100], [5_000_150, 10]]
    assert trades["message_type"].tolist() == ["E", "C", "P"]
    assert bs.unknown_ref == 0 and bs.open_orders_at_end == 1 and bs.crossed_rows == 0
    assert bs.executions == 1 and bs.exec_not_at_best == 0


def test_chunking_and_concat():
    data = stream()
    a = scan(io.BytesIO(data).read, SPY, chunk=1 << 20)
    b = scan(io.BytesIO(data).read, SPY, chunk=97)
    for f in a:
        assert np.array_equal(a[f], b[f])
    half = {f: v[:4] for f, v in a.items()}, {f: v[4:] for f, v in a.items()}
    c = concat_events(list(half))
    assert all(np.array_equal(a[f], c[f]) for f in a)


def test_book_from_parts_matches_whole():
    ev = scan(io.BytesIO(stream()).read, SPY)
    cut = 3  # split inside the day, between two messages
    parts = [{f: v[:cut] for f, v in ev.items()}, {f: v[cut:] for f, v in ev.items()}]
    a, ta = build_book(ev, MIDNIGHT)
    b, tb = build_book(parts, MIDNIGHT)
    pd.testing.assert_frame_equal(a, b)
    pd.testing.assert_frame_equal(ta, tb)


def test_book_from_lazy_parts_with_empty_ones():
    ev = scan(io.BytesIO(stream()).read, SPY)
    empty = {f: v[:0] for f, v in ev.items()}
    parts = [lambda: empty, lambda: {f: v[:5] for f, v in ev.items()}, lambda: empty,
             lambda: {f: v[5:] for f, v in ev.items()}, lambda: empty]
    a, ta = build_book(ev, MIDNIGHT)
    b, tb = build_book(parts, MIDNIGHT)
    pd.testing.assert_frame_equal(a, b)
    pd.testing.assert_frame_equal(ta, tb)


def test_book_matches_brute_force_on_random_events(monkeypatch):
    """Many adds/cancels/replaces across many prices, with the lazy price heaps
    rebuilt often: every bbo row equals a brute-force best bid/ask over all live orders."""
    import heapq
    import random
    import src.research.nasdaq_itch as ni
    monkeypatch.setattr(ni, "HEAP_SLACK", 8)
    rebuilt, real_heapify = [], heapq.heapify

    def counting(h):
        rebuilt.append(1)
        real_heapify(h)
    monkeypatch.setattr(ni.heapq, "heapify", counting)
    from src.research.nasdaq_itch import EVENT_FIELDS
    rng = random.Random(7)
    live, rows, ref, t = {}, [], 1, 10 * H
    for _ in range(30_000):
        t += rng.choice([0, 0, 1, 5])
        op = rng.random()
        if op < 0.45 or not live:
            side = rng.choice([66, 83])
            px = 5_000_000 + (rng.randint(-3000, -1) if side == 66 else rng.randint(1, 3000)) * 100
            live[ref] = [side, px, rng.randint(1, 5) * 100]
            rows.append((65, t, ref, 0, side, live[ref][2], px, 0, 0)); ref += 1
        elif op < 0.75:
            r = rng.choice(list(live)); rows.append((68, t, r, 0, 0, 0, 0, 0, 0)); del live[r]
        elif op < 0.9:
            r = rng.choice(list(live)); o = live.pop(r)
            px = o[1] + rng.choice([-100, 100]) if (o[1] - 5_000_000) * (1 if o[0] == 83 else -1) > 100 else o[1]
            live[ref] = [o[0], px, rng.randint(1, 5) * 100]
            rows.append((85, t, r, ref, 0, live[ref][2], px, 0, 0)); ref += 1
        else:
            r = rng.choice(list(live)); q = min(100, live[r][2]); live[r][2] -= q
            rows.append((88, t, r, 0, 0, q, 0, 0, 0))
            if live[r][2] == 0:
                del live[r]
    ev = {f: np.array(c, dtype="int64") for f, c in zip(EVENT_FIELDS, zip(*rows))}
    bbo, _ = build_book(ev, 0)
    # brute force replay, one state per timestamp
    book, exp, last = {}, [], None
    for i, (k, ts_, r, r2, sd, sh, px, _, _) in enumerate(rows):
        if k == 65:
            book[r] = [sd, px, sh]
        elif k == 68:
            del book[r]
        elif k == 85:
            o = book.pop(r); book[r2] = [o[0], px, sh]
        else:
            book[r][2] -= sh
            if book[r][2] == 0:
                del book[r]
        if i + 1 < len(rows) and rows[i + 1][1] == ts_:
            continue
        def top(s, f):
            ps = [o[1] for o in book.values() if o[0] == s]
            if not ps:
                return -1, 0
            p = f(ps)
            return p, sum(o[2] for o in book.values() if o[0] == s and o[1] == p)
        state = (*top(66, max), *top(83, min))
        if state != last:
            exp.append((ts_, *state)); last = state
    got = [(int(r.ts_exch_ns), -1 if r.bid_px is pd.NA else int(r.bid_px), int(r.bid_sz),
            -1 if r.ask_px is pd.NA else int(r.ask_px), int(r.ask_sz)) for r in bbo.itertuples()]
    assert got == exp
    assert len(rebuilt) >= 3  # the rebuild path really ran
