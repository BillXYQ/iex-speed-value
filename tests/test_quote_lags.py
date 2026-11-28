"""NASDAQ -> IEX exposed-quote response lags on a hand-built scenario."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.research.quote_lags import attribute, fast_slow_table, find_events, summarize

T0 = 1_741_014_000_000_000_123
MS, US = 1_000_000, 1_000
P = lambda d: round(d * 10_000)  # noqa: E731


def bbo(venue, rows):
    df = pd.DataFrame(rows, columns=["t", "bid_px", "ask_px", "seq"])
    df["ts_exch_ns"] = T0 + df.pop("t")
    return df.assign(venue=venue, symbol="SPY", bid_sz=100, ask_sz=100)


NASDAQ = bbo("NASDAQ", [
    (0, P(500.05), P(500.06), 1),
    (1 * MS, P(500.02), P(500.03), 2),          # bid -3 ticks: IEX bid 500.04 exposed (and crossed)
    (10 * MS, P(500.02), P(500.07), 3),         # ask +4 ticks: IEX ask 500.05 exposed
    (20 * MS, P(500.00), P(500.07), 4),         # bid -2 ticks: IEX bid 500.01 exposed ...
    (20 * MS + 100 * US, P(500.02), P(500.07), 5),  # ... but NASDAQ comes back first
    (30 * MS, P(500.02), P(500.10), 6),         # ask +3: IEX ask 500.09 exposed, IEX never moves
    (50 * MS, P(499.98), P(500.10), 7),         # bid -4: IEX data ends before the window does
])
IEX = bbo("IEX", [
    (0, P(500.04), P(500.05), 1),
    (1 * MS + 200 * US, P(500.01), P(500.05), 11),    # bid leaves 500.04 after 200us
    (10 * MS + 600 * US, P(500.01), P(500.09), 12),   # ask leaves 500.05 after 600us
    (40 * MS, P(500.01), P(500.09), 13),              # size-only change, outside event 4's window
])


def test_events_and_outcomes():
    ev = find_events(NASDAQ, IEX)
    assert ev["side"].tolist() == ["bid", "ask", "bid", "ask", "bid"]
    assert ev["outcome"].tolist() == ["responded", "responded", "nasdaq_reverted", "censored", "data_end"]
    assert ev["lag_us"].iloc[:2].tolist() == [200.0, 600.0]
    assert ev["fast"].iloc[:2].tolist() == [True, False]
    assert ev["crossed"].tolist() == [True, False, False, False, False]
    assert ev["iex_exposed_px"].iloc[0] == P(500.04) and ev["move_ticks"].iloc[0] == 3
    assert int(ev["t_resp_ns"].iloc[0]) == T0 + 1 * MS + 200 * US   # exact ns

    s = summarize(ev)
    assert s["events"] == 5 and s["outcome_responded"] == 2 and s["fast_share_of_responses"] == 0.5
    assert np.isclose(s["lag_us_p50"], 400.0)


def test_min_move_and_window():
    assert len(find_events(NASDAQ, IEX, min_move_ticks=3)) == 4          # drops the 2-tick event
    ev = find_events(NASDAQ, IEX, window_us=500)
    assert ev["outcome"].iloc[1] == "censored"                          # 600us response is outside


def test_attribution_and_fast_slow_table():
    labelled = pd.DataFrame({"seq": [11, 11, 12], "label": ["dlimit_adjust", "add", "cancel"]})
    ev = attribute(find_events(NASDAQ, IEX), labelled)
    assert ev["resp_label"].iloc[:2].tolist() == ["dlimit_adjust", "cancel"]
    assert ev["resp_group"].iloc[0] == "IEX D-Limit reprice"
    t = fast_slow_table(ev)
    assert t.loc["IEX D-Limit reprice", "< 350µs"] == 1.0
    assert t.loc["cancel", "≥ 350µs"] == 1.0
    assert fast_slow_table(find_events(NASDAQ, IEX)).empty            # no labels: no table
