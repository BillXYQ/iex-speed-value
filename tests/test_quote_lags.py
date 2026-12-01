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
    assert ev["locked"].tolist() == [False] * 5
    assert ev["iex_exposed_px"].iloc[0] == P(500.04) and ev["move_ticks"].iloc[0] == 3
    assert int(ev["t_resp_ns"].iloc[0]) == T0 + 1 * MS + 200 * US   # exact ns

    s = summarize(ev)
    assert s["events"] == 5 and s["outcome_responded"] == 2 and s["fast_share_of_responses"] == 0.5
    # Kaplan-Meier: censored events stay in the risk set, so the median is 600, not the
    # conditional 400 you get by dropping the slow ones
    assert np.isclose(s["cond_lag_us_p50"], 400.0)
    assert np.isclose(s["km_lag_us_p50"], 600.0)
    assert np.isclose(s["still_stale_at_L0"], 2 / 3)     # at 350µs one of three at risk had left


def test_min_move_and_window():
    assert len(find_events(NASDAQ, IEX, min_move_ticks=3)) == 4          # drops the 2-tick event
    ev = find_events(NASDAQ, IEX, window_us=500)
    assert ev["outcome"].iloc[1] == "censored"                          # 600us response is outside


def test_attribution_and_fast_slow_table():
    labelled = pd.DataFrame({"seq": [11, 11, 12], "label": ["dlimit_adjust", "add", "cancel"]})
    ev = attribute(find_events(NASDAQ, IEX), labelled)
    assert ev["resp_label"].iloc[:2].tolist() == ["dlimit_adjust", "cancel"]
    assert ev["resp_group"].iloc[0] == "IEX D-Limit reprice (batch)"
    t = fast_slow_table(ev)
    assert t.loc["IEX D-Limit reprice (batch)", "0 to < 350µs"] == 1.0
    assert t.loc["cancel", "≥ 350µs"] == 1.0
    assert fast_slow_table(find_events(NASDAQ, IEX)).empty            # no labels: no table


def test_predictive_reprice_gives_negative_lag():
    """IEX leaves the stale price 50µs *before* NASDAQ moves (the Signal predicted it)."""
    nas = bbo("NASDAQ", [(0, P(500.05), P(500.06), 1), (1 * MS, P(500.02), P(500.06), 2)])
    iex = bbo("IEX", [(0, P(500.04), P(500.07), 1), (1 * MS - 50 * US, P(500.01), P(500.07), 2)])
    ev = find_events(nas, iex)
    assert len(ev) == 1 and ev.loc[0, "ref"] == "pre"
    assert ev.loc[0, "lag_us"] == -50.0 and ev.loc[0, "early"]
    assert ev.loc[0, "speed"] == "before NASDAQ (< 0)"
    assert find_events(nas, iex, pre_window_us=0).empty   # the old definition missed it entirely


def test_repeat_exposure_is_flagged():
    """NASDAQ falls twice in 20µs while IEX sits at 500.04: the second move is a repeat."""
    nas = bbo("NASDAQ", [(0, P(500.05), P(500.06), 1), (1 * MS, P(500.03), P(500.06), 2),
                         (1 * MS + 20 * US, P(500.02), P(500.06), 3)])
    iex = bbo("IEX", [(0, P(500.04), P(500.07), 1), (1 * MS + 400 * US, P(500.01), P(500.07), 2)])
    ev = find_events(nas, iex)
    assert ev["first_exposure"].tolist() == [True, False]
    assert ev["lag_us"].tolist() == [400.0, 380.0]


def test_same_timestamp_response_keeps_the_right_seq():
    """At the same ns, seq 21 takes out the stale bid and seq 22 changes the ask:
    the response must be seq 21."""
    nas = bbo("NASDAQ", [(0, P(500.05), P(500.06), 1), (1 * MS, P(500.02), P(500.03), 2)])
    iex = bbo("IEX", [(0, P(500.04), P(500.07), 1),
                      (1 * MS + 500 * US, P(500.01), P(500.07), 21),
                      (1 * MS + 500 * US, P(500.01), P(500.08), 22)])
    ev = find_events(nas, iex)
    assert int(ev.loc[0, "resp_seq"]) == 21
    labelled = pd.DataFrame({"seq": [21, 22], "label": ["execute", "add"]})
    assert attribute(ev, labelled).loc[0, "resp_label"] == "execute"


def test_locked_is_not_crossed():
    nas = bbo("NASDAQ", [(0, P(500.05), P(500.06), 1), (1 * MS, P(500.03), P(500.04), 2)])
    iex = bbo("IEX", [(0, P(500.04), P(500.07), 1), (2 * MS, P(500.01), P(500.07), 2)])
    ev = find_events(nas, iex)
    assert ev.loc[0, "locked"] and not ev.loc[0, "crossed"]   # IEX bid 500.04 == NASDAQ ask 500.04


def _levels(rows):
    """rows: (t, side, price, size, seq)"""
    df = pd.DataFrame(rows, columns=["t", "side", "price", "size", "seq"])
    df["ts_exch_ns"] = T0 + df.pop("t")
    return df.assign(flags=1)


def test_level_attribution_shift_cancel_execute():
    """Three NASDAQ drops; IEX's stale 500.04 bid leaves by (1) moving one tick back,
    (2) vanishing, (3) being traded through."""
    from src.research.quote_lags import attribute_levels
    nas = bbo("NASDAQ", [(0, P(500.05), P(500.06), 1),
                         (1 * MS, P(500.02), P(500.06), 2), (5 * MS, P(500.05), P(500.06), 3),
                         (11 * MS, P(500.02), P(500.06), 4), (15 * MS, P(500.05), P(500.06), 5),
                         (21 * MS, P(500.02), P(500.06), 6)])
    t1, t2, t3 = 1 * MS + 100 * US, 11 * MS + 600 * US, 21 * MS + 400 * US
    iex = bbo("IEX", [(0, P(500.04), P(500.07), 10),
                      (t1, P(500.03), P(500.07), 11), (5 * MS, P(500.04), P(500.07), 12),
                      (t2, P(500.01), P(500.07), 13), (15 * MS, P(500.04), P(500.07), 14),
                      (t3, P(500.01), P(500.07), 15)])
    lv = _levels([(0, "B", P(500.04), 300, 1),
                  (t1, "B", P(500.04), 0, 11), (t1, "B", P(500.03), 300, 11),      # 300 shares move back
                  (5 * MS, "B", P(500.04), 200, 12),
                  (t2, "B", P(500.04), 0, 13),                                     # 200 shares vanish
                  (15 * MS, "B", P(500.04), 100, 14),
                  (t3, "B", P(500.04), 0, 15)])                                    # 100 shares traded
    trades = pd.DataFrame({"ts_exch_ns": [T0 + t3], "price": [P(500.04)], "size": [100]})
    ev = attribute_levels(find_events(nas, iex, pre_window_us=0), lv, trades)
    resp = ev[ev["outcome"] == "responded"]
    assert resp["resp_label"].tolist() == ["shift_one_tick", "removed", "executed"]
    assert resp["level_removed"].tolist() == [300, 200, 100]
    t = fast_slow_table(ev)
    assert t.loc["level moved 1 tick back (D-Limit-like)", "0 to < 350µs"] == 1.0


def test_busy_columns_and_quiet_mask():
    from src.research.quote_lags import add_busy_columns, quiet_mask
    nas = bbo("NASDAQ", [(0, P(500.05), P(500.06), 1), (1 * MS, P(500.02), P(500.06), 2),       # quiet move
                         (5 * MS - 200 * US, P(500.05), P(500.07), 3),                            # NASDAQ busy
                         (5 * MS, P(500.02), P(500.07), 4)])
    iex = bbo("IEX", [(0, P(500.04), P(500.08), 10), (1 * MS + 100 * US, P(500.01), P(500.08), 11),
                      (4 * MS, P(500.04), P(500.08), 12), (5 * MS + 100 * US, P(500.01), P(500.08), 13)])
    ev = add_busy_columns(find_events(nas, iex, pre_window_us=0), nas, iex)
    assert ev["t0_ns"].tolist() == [T0 + 1 * MS, T0 + 5 * MS]
    assert ev["nas_gap_us"].tolist() == [1000.0, 200.0]
    assert ev["iex_gap_us"].tolist() == [1000.0, 1000.0]
    assert quiet_mask(ev, 1000).tolist() == [True, False]
    assert quiet_mask(ev, 150).tolist() == [True, True]
