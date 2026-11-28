"""Cross-venue best bid/offer from per-venue bbo tables."""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.research.nbbo import build_nbbo

T0 = 1_740_000_000_123_456_789


def bbo(venue, rows):
    return pd.DataFrame(rows, columns=["ts_exch_ns", "bid_px", "ask_px"]).assign(venue=venue).astype(
        {"ts_exch_ns": "int64", "bid_px": "Int64", "ask_px": "Int64"})


def test_build_nbbo():
    iex = bbo("IEX", [(T0 + 0, 100, 105), (T0 + 30, None, 105)])    # IEX bid side empties at +30
    nas = bbo("NASDAQ", [(T0 + 10, 101, 104), (T0 + 20, 101, 103), (T0 + 30, 99, 103)])
    n = build_nbbo([iex, nas])
    assert n["ts_exch_ns"].tolist() == [T0, T0 + 10, T0 + 20, T0 + 30]  # exact ns kept
    assert n["bid_px"].tolist() == [100, 101, 101, 99]  # +30: IEX empty, NASDAQ 99
    assert n["ask_px"].tolist() == [105, 104, 103, 103]
    assert n["n_bid_venues"].tolist() == [1, 2, 2, 1]
