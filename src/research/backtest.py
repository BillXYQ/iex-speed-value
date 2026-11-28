"""Event-level Python backtest of the stale-quote taker (docs/strategy_spec.md).

Works on two `bbo` tables (IEX and NASDAQ, Aditi's format) so it can run as soon
as both parsers produce output, and it cross-checks the Strategy Studio sweep.

For every NASDAQ best bid/offer update at t0 (NASDAQ exchange time):
  * buy signal  if IEX ask <= NASDAQ bid - N ticks, sell signal if IEX bid >= NASDAQ ask + N ticks,
    using the IEX quote in force at t0;
  * the IEX IOC (limit = stale IEX price, <= max_order shares) reaches IEX's book at
    ta = t0 + L + 350us and fills against IEX's best price at ta if it is at or
    better than the limit, up to the displayed size there;
  * each fill is hedged on NASDAQ at th = ta + L at the best price there if within
    hedge_slack ticks of the signal price, retried every retry_ms up to max_retry_ms,
    then flattened at the best price however bad.

Simplifications (state them in the report):
  * top of book only: an IOC does not walk deeper IEX levels; NASDAQ hedges fill in full
    at the top price;
  * no market impact; to avoid taking the same historical quote twice, after a fill a
    side is blocked at that IEX price until IEX's best price on that side changes;
  * one order per side in flight (from t0 until the hedge completes);
  * the IEX and NASDAQ clocks are taken as comparable.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .fees import load_fees, sec_fee_rate, take_fee_per_share
from .schema import PRICE_SCALE

TICK = PRICE_SCALE // 100
US, MS = 1_000, 1_000_000
IEX_INBOUND_US = 350


@dataclass
class Params:
    latency_us: float = 0.0       # L, one-way reaction latency
    min_edge_ticks: int = 3       # N
    max_order: int = 100
    hedge_slack_ticks: int = 1
    retry_ms: float = 1.0
    max_retry_ms: float = 100.0
    speed_bump_us: float = IEX_INBOUND_US
    start: dt.time = dt.time(9, 30, 30)
    end: dt.time = dt.time(15, 59, 0)
    tz: str = "America/New_York"


@dataclass
class _Book:
    """Best bid/offer of one venue as step functions of time (state in force at t, inclusive)."""
    ts: np.ndarray
    bid: np.ndarray
    bid_sz: np.ndarray
    ask: np.ndarray
    ask_sz: np.ndarray

    @classmethod
    def from_bbo(cls, bbo: pd.DataFrame) -> "_Book":
        b = bbo.sort_values(["ts_exch_ns", "seq"], kind="stable").drop_duplicates("ts_exch_ns", keep="last")
        f = lambda c: b[c].astype("Float64").to_numpy(dtype="float64", na_value=np.nan)  # noqa: E731
        return cls(b["ts_exch_ns"].to_numpy(dtype="int64"), f("bid_px"), f("bid_sz"), f("ask_px"), f("ask_sz"))

    def at(self, t: int) -> tuple[float, float, float, float]:
        i = np.searchsorted(self.ts, t, side="right") - 1
        if i < 0:
            return (np.nan, np.nan, np.nan, np.nan)
        return self.bid[i], self.bid_sz[i], self.ask[i], self.ask_sz[i]


@dataclass
class Result:
    params: Params
    trades: pd.DataFrame
    summary: dict = field(default_factory=dict)


def _hedge(nas: _Book, side: str, t: int, limit: float, p: Params) -> tuple[int, float, str]:
    """Return (time, price, how) of the NASDAQ hedge. side is the hedge side ('S' sells at bid)."""
    tries = int(p.max_retry_ms / p.retry_ms)
    for k in range(tries + 1):
        tk = t + int(k * p.retry_ms * MS)
        bid, _, ask, _ = nas.at(tk)
        px = bid if side == "S" else ask
        ok = px >= limit if side == "S" else px <= limit
        if not np.isnan(px) and ok:
            return tk, px, "hedged" if k == 0 else "hedged_retry"
    bid, _, ask, _ = nas.at(t + int(p.max_retry_ms * MS))
    return t + int(p.max_retry_ms * MS), (bid if side == "S" else ask), "flattened"


def run(iex_bbo: pd.DataFrame, nasdaq_bbo: pd.DataFrame, trade_date: dt.date, p: Params) -> pd.DataFrame:
    """Simulate one day; returns one row per signal (filled or not)."""
    iex, nas = _Book.from_bbo(iex_bbo), _Book.from_bbo(nasdaq_bbo)
    lo = int(pd.Timestamp.combine(trade_date, p.start).tz_localize(p.tz).value)
    hi = int(pd.Timestamp.combine(trade_date, p.end).tz_localize(p.tz).value)
    delay_ns = int((p.latency_us + p.speed_bump_us) * US)
    lat_ns = int(p.latency_us * US)
    n = p.min_edge_ticks * TICK

    busy_until = {"B": -1, "S": -1}
    blocked_px = {"B": np.nan, "S": np.nan}   # IEX price we already took on that side
    rows = []
    # vectorized pre-filter: only NASDAQ updates where either side is stale by >= N ticks
    j = np.searchsorted(iex.ts, nas.ts, side="right") - 1
    ok_j = j >= 0
    jj = np.where(ok_j, j, 0)
    i_bid = np.where(ok_j, iex.bid[jj], np.nan)
    i_ask = np.where(ok_j, iex.ask[jj], np.nan)
    with np.errstate(invalid="ignore"):
        cand = ((nas.ts >= lo) & (nas.ts < hi) & (nas.bid < nas.ask)
                & ((i_ask <= nas.bid - n) | (i_bid >= nas.ask + n)))
    for i in np.flatnonzero(cand):
        t0 = int(nas.ts[i])
        nb, na = nas.bid[i], nas.ask[i]
        ib, ib_sz, ia, ia_sz = iex.at(t0)
        for side, stale, ok in (("B", ia, (not np.isnan(ia)) and ia <= nb - n),
                                ("S", ib, (not np.isnan(ib)) and ib >= na + n)):
            if not ok:
                continue
            cur_best = ia if side == "B" else ib
            if cur_best != blocked_px[side]:
                blocked_px[side] = np.nan       # IEX price moved since our last fill: unblock
            if t0 < busy_until[side] or stale == blocked_px[side]:
                continue
            sig_px = nb if side == "B" else na  # NASDAQ price we expect to hedge at
            shown = ia_sz if side == "B" else ib_sz
            qty_sent = int(min(p.max_order, shown)) if not np.isnan(shown) else p.max_order
            ta = t0 + delay_ns
            b2, b2_sz, a2, a2_sz = iex.at(ta)
            px2, sz2 = (a2, a2_sz) if side == "B" else (b2, b2_sz)
            fills = (not np.isnan(px2)) and (px2 <= stale if side == "B" else px2 >= stale)
            row = dict(t0_ns=t0, side=side, edge_ticks=round(abs(sig_px - stale) / TICK),
                       iex_limit=stale, nasdaq_px=sig_px, qty_sent=qty_sent, t_iex_ns=ta,
                       iex_px_at_arrival=px2, filled=0, fill_px=np.nan,
                       t_hedge_ns=pd.NA, hedge_px=np.nan, outcome="iex_gone")
            if fills:
                q = int(min(qty_sent, sz2)) if not np.isnan(sz2) else qty_sent
                hside = "S" if side == "B" else "B"
                limit = sig_px - p.hedge_slack_ticks * TICK if hside == "S" else sig_px + p.hedge_slack_ticks * TICK
                th, hpx, how = _hedge(nas, hside, ta + lat_ns, limit, p)
                row.update(filled=q, fill_px=px2, t_hedge_ns=th, hedge_px=hpx, outcome=how)
                busy_until[side] = th
                blocked_px[side] = stale
            else:
                busy_until[side] = ta
            rows.append(row)

    cols = ["t0_ns", "side", "edge_ticks", "iex_limit", "nasdaq_px", "qty_sent", "t_iex_ns",
            "iex_px_at_arrival", "filled", "fill_px", "t_hedge_ns", "hedge_px", "outcome"]
    df = pd.DataFrame(rows, columns=cols)
    df["t_hedge_ns"] = df["t_hedge_ns"].astype("Int64")
    # gross PnL in $: buy IEX / sell NASDAQ, or sell IEX / buy NASDAQ
    sign = np.where(df["side"] == "B", 1, -1)
    df["gross_pnl"] = sign * (df["hedge_px"] - df["fill_px"]).fillna(0) * df["filled"] / PRICE_SCALE
    return df


def add_fees(trades: pd.DataFrame, trade_date: dt.date, scenarios=("base", "iex_tier2", "zero"),
             fees: dict | None = None) -> pd.DataFrame:
    """Add fees_<scenario> and net_<scenario> columns ($). Section 31 applies to the sell leg."""
    fees = fees or load_fees()
    d = trades.copy()
    sell_px = np.where(d["side"] == "B", d["hedge_px"], d["fill_px"]) / PRICE_SCALE
    sec = sec_fee_rate(trade_date, fees) * d["filled"] * np.nan_to_num(sell_px)
    for sc in scenarios:
        per_share = take_fee_per_share("iex", sc, fees) + take_fee_per_share("nasdaq", sc, fees)
        d[f"fees_{sc}"] = d["filled"] * per_share + (sec if sc != "zero" else 0.0)
        d[f"net_{sc}"] = d["gross_pnl"] - d[f"fees_{sc}"]
    return d


def summarize(trades: pd.DataFrame, scenarios=("base", "iex_tier2", "zero")) -> dict:
    filled = trades[trades["filled"] > 0]
    shares = int(filled["filled"].sum())
    out = {
        "signals": int(len(trades)),
        "filled_orders": int(len(filled)),
        "fill_rate": float(len(filled) / len(trades)) if len(trades) else np.nan,
        "shares": shares,
        "gross_pnl": float(trades["gross_pnl"].sum()),
        "hedged_first_try": int((trades["outcome"] == "hedged").sum()),
        "hedged_retry": int((trades["outcome"] == "hedged_retry").sum()),
        "flattened": int((trades["outcome"] == "flattened").sum()),
    }
    for sc in scenarios:
        col = f"net_{sc}"
        if col in trades:
            out[col] = float(trades[col].sum())
            out[f"{col}_per_share"] = out[col] / shares if shares else np.nan
    return out


def sweep(iex_bbo: pd.DataFrame, nasdaq_bbo: pd.DataFrame, trade_date: dt.date,
          latencies_us, edges_ticks, base: Params | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Run the grid; return (summary table, all trades with latency_us / min_edge_ticks columns)."""
    base = base or Params()
    summaries, all_trades = [], []
    for n in edges_ticks:
        for lat in latencies_us:
            p = Params(**{**base.__dict__, "latency_us": float(lat), "min_edge_ticks": int(n)})
            t = add_fees(run(iex_bbo, nasdaq_bbo, trade_date, p), trade_date)
            summaries.append({"latency_us": float(lat), "min_edge_ticks": int(n), **summarize(t)})
            all_trades.append(t.assign(latency_us=float(lat), min_edge_ticks=int(n)))
    return pd.DataFrame(summaries), pd.concat(all_trades, ignore_index=True)


def find_cliff(table: pd.DataFrame, col: str = "net_base", drop: float = 0.5) -> float | None:
    """Smallest latency where `col` falls to <= drop x its value at the smallest latency.

    Returns None if the strategy is not profitable at the smallest latency (no cliff to
    find) or if PnL never falls that far within the grid; use `is_profitable_at_zero`
    to tell the two apart.
    """
    t = table.sort_values("latency_us")
    if t.empty or t[col].iloc[0] <= 0:
        return None
    thr = t[col].iloc[0] * drop
    hit = t[(t["latency_us"] > t["latency_us"].iloc[0]) & (t[col] <= thr)]
    return float(hit["latency_us"].iloc[0]) if len(hit) else None


def is_profitable_at_zero(table: pd.DataFrame, col: str = "net_base") -> bool:
    t = table.sort_values("latency_us")
    return bool(len(t)) and t[col].iloc[0] > 0
