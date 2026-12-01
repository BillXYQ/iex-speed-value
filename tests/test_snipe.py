"""Improved IEX quotes: time until another trader trades against them."""

import numpy as np
import pandas as pd

from src.research.snipe import improved_quotes, summarize

T0, US, MS = 1_739_370_600_000_000_000, 1_000, 1_000_000


def P(x):
    return int(round(x * 10_000))


def test_outcomes():
    # (t, bid, bid_sz, ask, ask_sz)
    b = [(0, 500.00, 100, 500.10, 100),
         (1 * MS, 500.03, 200, 500.10, 100),              # improved bid 500.03
         (1 * MS + 450 * US, 500.03, 100, 500.10, 100),   # traded against: sniped after 450 µs
         (3 * MS, 500.05, 100, 500.10, 100),              # improved bid 500.05
         (3 * MS + 200 * US, 500.06, 100, 500.10, 100),   # 500.05 outbid after 200 µs; 500.06 improved
         (3 * MS + 500 * US, 500.03, 100, 500.10, 100),   # 500.06 withdrawn after 300 µs
         (5 * MS, 500.03, 100, 500.08, 300),              # improved ask 500.08
         (5 * MS + 600 * US, 500.03, 100, 500.08, 200),   # sniped after 600 µs (the 5.1 ms trade was hidden)
         (7 * MS, 500.04, 100, 500.08, 200)]              # improved bid, never resolved: censored
    bbo = pd.DataFrame(b, columns=["t", "bid_px", "bid_sz", "ask_px", "ask_sz"])
    bbo["ts_exch_ns"] = T0 + bbo.pop("t")
    for c in ("bid_px", "ask_px"):
        bbo[c] = pd.array([P(x) for x in bbo[c]], dtype="Int64")
    lv = pd.DataFrame([(0, "B", 500.00, 100), (0, "S", 500.10, 100),
                       (1 * MS, "B", 500.03, 200), (1 * MS + 450 * US, "B", 500.03, 100),
                       (3 * MS, "B", 500.05, 100), (3 * MS + 200 * US, "B", 500.06, 100),
                       (3 * MS + 500 * US, "B", 500.06, 0), (3 * MS + 500 * US, "B", 500.05, 0),
                       (5 * MS, "S", 500.08, 300), (5 * MS + 600 * US, "S", 500.08, 200),
                       (7 * MS, "B", 500.04, 100)], columns=["t", "side", "price", "size"])
    lv["ts_exch_ns"] = T0 + lv.pop("t")
    lv["price"] = [P(x) for x in lv["price"]]
    lv["seq"] = np.arange(len(lv))
    tr = pd.DataFrame({"ts_exch_ns": [T0 + 1 * MS + 450 * US, T0 + 5 * MS + 100 * US, T0 + 5 * MS + 600 * US],
                       "price": [P(500.03), P(500.08), P(500.08)], "size": [100, 50, 100],
                       "message_type": ["T", "T", "T"]})
    ev = improved_quotes(bbo, lv, tr)
    got = list(zip(ev["side"], ev["price"], ev["outcome"], ev["time_us"]))
    assert got == [("bid", P(500.03), "sniped", 450.0), ("bid", P(500.05), "outbid", 200.0),
                   ("bid", P(500.06), "withdrawn", 300.0), ("ask", P(500.08), "sniped", 600.0),
                   ("bid", P(500.04), "censored", 0.0)]
    s = summarize(ev)
    assert s["improvements"] == 5 and s["sniped"] == 2
    assert s["sniped_within_500us"] == 0.2 and s["sniped_within_1000us"] == 0.4
    assert s["share_of_snipes_under_350us"] == 0.0
