"""Python stale-quote backtest on a hand-built two-venue scenario."""

import datetime as dt
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.research.backtest import Params, add_fees, find_breakeven, find_cliff, run, summarize, sweep

DAY = dt.date(2025, 3, 3)
T0 = int(pd.Timestamp("2025-03-03 10:00:00", tz="America/New_York").value) + 123  # odd ns
MS, US = 1_000_000, 1_000
P = lambda d: round(d * 10_000)  # noqa: E731


def bbo(venue, rows):
    df = pd.DataFrame(rows, columns=["t", "bid_px", "bid_sz", "ask_px", "ask_sz"])
    df["ts_exch_ns"] = T0 + df.pop("t")
    df["seq"] = range(len(df))
    return df.assign(venue=venue, symbol="SPY")


def iex():
    # IEX still shows the old 500.01 offer until 1.6 ms after NASDAQ jumps at 1 ms
    return bbo("IEX", [(0, P(499.99), 200, P(500.01), 300),
                       (1 * MS + 600 * US, P(499.99), 200, P(500.06), 300)])


def nasdaq(after_fill=None):
    rows = [(0, P(500.00), 500, P(500.01), 500),
            (1 * MS, P(500.05), 500, P(500.06), 500),        # jump: IEX offer is 4 ticks stale
            (1 * MS + 200 * US, P(500.05), 400, P(500.06), 500),  # size-only update: busy, no new order
            (1 * MS + 500 * US, P(500.05), 300, P(500.06), 500)]  # not busy, but that IEX price was taken
    return bbo("NASDAQ", rows + (after_fill or []))


def test_fill_hedge_and_fees():
    t = add_fees(run(iex(), nasdaq(), DAY, Params(latency_us=0, min_edge_ticks=3)), DAY)
    assert len(t) == 1                       # repeat signals suppressed
    r = t.iloc[0]
    assert r["side"] == "B" and r["edge_ticks"] == 4 and r["outcome"] == "hedged"
    assert r["t_iex_ns"] == T0 + 1 * MS + 350 * US
    assert r["filled"] == 100 and r["fill_px"] == P(500.01) and r["hedge_px"] == P(500.05)
    assert r["gross_pnl"] == pytest.approx(4.00)
    sec = 27.80e-6 * 100 * 500.05
    assert r["fees_base"] == pytest.approx(100 * 0.006 + sec)
    assert r["net_zero"] == pytest.approx(4.00)
    assert r["fees_no_sec31"] == pytest.approx(100 * 0.006)      # exchange fees only
    assert not r["hedge_short"] and r["hedge_top_sz"] == 400        # size-only update at 1.2 ms


def test_latency_kills_the_trade_and_cliff():
    table, trades = sweep(iex(), nasdaq(), DAY, latencies_us=[0, 200, 300], edges_ticks=[3])
    assert table["filled_orders"].tolist() == [1, 1, 0]   # 1 ms + L + 350us vs. IEX update at 1.6 ms
    assert table.loc[2, "net_base"] == 0.0
    assert find_cliff(table) == 300.0
    assert find_breakeven(table) == 300.0
    losing = table.assign(net_base=-1.0)
    assert find_cliff(losing) is None   # never profitable: no cliff
    assert set(trades["latency_us"]) == {0.0, 200.0, 300.0}


def test_edge_threshold():
    t = run(iex(), nasdaq(), DAY, Params(min_edge_ticks=5))
    assert t.empty


def test_hedge_retry_and_flatten():
    base = [(0, P(500.00), 500, P(500.01), 500),
            (1 * MS, P(500.05), 500, P(500.06), 500),
            (1 * MS + 300 * US, P(500.03), 500, P(500.06), 500)]   # bid dips below the 500.04 limit
    t = run(iex(), bbo("NASDAQ", base + [(3 * MS, P(500.05), 500, P(500.06), 500)]), DAY, Params())
    r = t.iloc[0]
    # fill at 1.35 ms; retries every 1 ms: 2.35 (500.03, no), 3.35 (500.05, yes)
    assert r["outcome"] == "hedged_retry" and r["t_hedge_ns"] == T0 + 3 * MS + 350 * US

    t = run(iex(), bbo("NASDAQ", base), DAY, Params())
    r = t.iloc[0]
    assert r["outcome"] == "flattened" and r["hedge_px"] == P(500.03)
    assert r["t_hedge_ns"] == T0 + 101 * MS + 350 * US
    assert summarize(add_fees(t, DAY))["flattened"] == 1


def test_same_price_later_is_a_new_quote():
    """We take the stale 500.01 offer; two minutes later IEX's offer is back at 500.01
    after moving away. That is a new quote and must be tradable (the old price-based
    block kept it locked)."""
    S = 1_000_000_000
    iex_rows = [(0, P(499.99), 200, P(500.01), 300),
                (1 * MS + 600 * US, P(499.99), 200, P(500.06), 300),
                (120 * S, P(499.99), 200, P(500.01), 300),
                (120 * S + 1 * MS + 600 * US, P(499.99), 200, P(500.06), 300)]
    nas_rows = [(0, P(500.00), 500, P(500.01), 500),
                (1 * MS, P(500.05), 500, P(500.06), 500),
                (60 * S, P(500.00), 500, P(500.01), 500),
                (120 * S + 1 * MS, P(500.05), 500, P(500.06), 500)]
    t = run(bbo("IEX", iex_rows), bbo("NASDAQ", nas_rows), DAY, Params())
    assert (t["filled"] > 0).sum() == 2


def test_hedge_depth_and_missing_price():
    thin = [(0, P(500.00), 500, P(500.01), 500), (1 * MS, P(500.05), 50, P(500.06), 500)]
    t = run(iex(), bbo("NASDAQ", thin), DAY, Params())
    assert t.loc[0, "hedge_short"]                       # 100 shares vs 50 shown

    gone = [(0, P(500.00), 500, P(500.01), 500), (1 * MS, P(500.05), 500, P(500.06), 500),
            (1 * MS + 300 * US, None, 0, P(500.06), 500)]   # NASDAQ bid side empties before the hedge
    t = run(iex(), bbo("NASDAQ", gone), DAY, Params())
    assert t.loc[0, "outcome"] == "hedge_missing"
    assert summarize(add_fees(t, DAY))["hedge_missing"] == 1
