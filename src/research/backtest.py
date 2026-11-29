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
  * no market impact; to avoid taking the same historical quote twice, after a fill the
    IEX quote we hit is blocked: each spell of IEX's best price on a side gets a run id,
    and a side is blocked only while that same spell lasts (a later return to the same
    price is a new spell and tradable again);
  * NASDAQ depth is not modelled; `hedge_short` flags hedges larger than NASDAQ's
    displayed top-of-book size at the time;
  * one order per side in flight (from t0 until the hedge completes);
  * the IEX and NASDAQ clocks are taken as comparable.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .cliffs import breakeven_latency, half_life_latency, profitable_at_min_latency
from .fees import applies_section31, load_fees, sec_fee_rate, take_fee_per_share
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
    bid_run: np.ndarray = None   # id of the current spell of the best bid price
    ask_run: np.ndarray = None

    @staticmethod
    def _runs(px: np.ndarray) -> np.ndarray:
        prev = np.r_[np.nan, px[:-1]]
        same = (px == prev) | (np.isnan(px) & np.isnan(prev))
        return np.cumsum(~same)

    @classmethod
    def from_bbo(cls, bbo: pd.DataFrame) -> "_Book":
        b = bbo.sort_values(["ts_exch_ns", "seq"], kind="stable").drop_duplicates("ts_exch_ns", keep="last")
        f = lambda c: b[c].astype("Float64").to_numpy(dtype="float64", na_value=np.nan)  # noqa: E731
        bid, ask = f("bid_px"), f("ask_px")
        return cls(b["ts_exch_ns"].to_numpy(dtype="int64"), bid, f("bid_sz"), ask, f("ask_sz"),
                   cls._runs(bid), cls._runs(ask))

    def run_at(self, t: int, side: str) -> int:
        """Spell id of the best price a taker on `side` would hit ('B' hits the ask)."""
        i = np.searchsorted(self.ts, t, side="right") - 1
        if i < 0:
            return -1
        return int(self.ask_run[i] if side == "B" else self.bid_run[i])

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


def _hedge(nas: _Book, side: str, t: int, limit: float, p: Params) -> tuple[int, float, str, float]:
    """Return (time, price, how, NASDAQ top size) of the hedge. side is the hedge side ('S' sells at bid)."""
    tries = int(p.max_retry_ms / p.retry_ms)
    for k in range(tries + 1):
        tk = t + int(k * p.retry_ms * MS)
        bid, bid_sz, ask, ask_sz = nas.at(tk)
        px, sz = (bid, bid_sz) if side == "S" else (ask, ask_sz)
        ok = px >= limit if side == "S" else px <= limit
        if not np.isnan(px) and ok:
            return tk, px, "hedged" if k == 0 else "hedged_retry", sz
    t_end = t + int(p.max_retry_ms * MS)
    bid, bid_sz, ask, ask_sz = nas.at(t_end)
    px, sz = (bid, bid_sz) if side == "S" else (ask, ask_sz)
    return t_end, px, ("flattened" if not np.isnan(px) else "hedge_missing"), sz


def run(iex_bbo: pd.DataFrame, nasdaq_bbo: pd.DataFrame, trade_date: dt.date, p: Params) -> pd.DataFrame:
    """Simulate one day; returns one row per signal (filled or not)."""
    iex, nas = _Book.from_bbo(iex_bbo), _Book.from_bbo(nasdaq_bbo)
    lo = int(pd.Timestamp.combine(trade_date, p.start).tz_localize(p.tz).value)
    hi = int(pd.Timestamp.combine(trade_date, p.end).tz_localize(p.tz).value)
    delay_ns = int((p.latency_us + p.speed_bump_us) * US)
    lat_ns = int(p.latency_us * US)
    n = p.min_edge_ticks * TICK

    busy_until = {"B": -1, "S": -1}
    blocked_run = {"B": -1, "S": -1}   # spell of the IEX quote we already took on that side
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
            if t0 < busy_until[side] or iex.run_at(t0, side) == blocked_run[side]:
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
                       t_hedge_ns=pd.NA, hedge_px=np.nan, hedge_top_sz=np.nan, outcome="iex_gone")
            if fills:
                q = int(min(qty_sent, sz2)) if not np.isnan(sz2) else qty_sent
                hside = "S" if side == "B" else "B"
                limit = sig_px - p.hedge_slack_ticks * TICK if hside == "S" else sig_px + p.hedge_slack_ticks * TICK
                th, hpx, how, hsz = _hedge(nas, hside, ta + lat_ns, limit, p)
                row.update(filled=q, fill_px=px2, t_hedge_ns=th, hedge_px=hpx, hedge_top_sz=hsz, outcome=how)
                busy_until[side] = th
                blocked_run[side] = iex.run_at(ta, side)
            else:
                busy_until[side] = ta
            rows.append(row)

    cols = ["t0_ns", "side", "edge_ticks", "iex_limit", "nasdaq_px", "qty_sent", "t_iex_ns",
            "iex_px_at_arrival", "filled", "fill_px", "t_hedge_ns", "hedge_px", "hedge_top_sz", "outcome"]
    df = pd.DataFrame(rows, columns=cols)
    df["t_hedge_ns"] = pd.array([r["t_hedge_ns"] if r["t_hedge_ns"] is not pd.NA else None for r in rows],
                                dtype="Int64")
    df["hedge_short"] = (df["filled"] > 0) & (df["filled"] > df["hedge_top_sz"]).fillna(False)
    # gross PnL in $: buy IEX / sell NASDAQ, or sell IEX / buy NASDAQ. A hedge with no NASDAQ
    # price (outcome hedge_missing) counts as 0 here and is reported separately by summarize().
    sign = np.where(df["side"] == "B", 1, -1)
    df["gross_pnl"] = sign * (df["hedge_px"] - df["fill_px"]).fillna(0) * df["filled"] / PRICE_SCALE
    return df


SCENARIOS = ("base", "iex_tier2", "no_sec31", "zero")


def add_fees(trades: pd.DataFrame, trade_date: dt.date, scenarios=SCENARIOS,
             fees: dict | None = None) -> pd.DataFrame:
    """Add fees_<scenario> and net_<scenario> columns ($). Section 31 applies to the sell
    leg in scenarios that have it (config/fees.yaml)."""
    fees = fees or load_fees()
    d = trades.copy()
    sell_px = np.where(d["side"] == "B", d["hedge_px"], d["fill_px"]) / PRICE_SCALE
    sec = sec_fee_rate(trade_date, fees) * d["filled"] * np.nan_to_num(sell_px)
    for sc in scenarios:
        per_share = take_fee_per_share("iex", sc, fees) + take_fee_per_share("nasdaq", sc, fees)
        d[f"fees_{sc}"] = d["filled"] * per_share + (sec if applies_section31(sc, fees) else 0.0)
        d[f"net_{sc}"] = d["gross_pnl"] - d[f"fees_{sc}"]
    return d


def summarize(trades: pd.DataFrame, scenarios=SCENARIOS) -> dict:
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
        "hedge_missing": int((trades["outcome"] == "hedge_missing").sum()),
        "hedge_short_share": float(trades.loc[trades["filled"] > 0, "hedge_short"].mean()) if len(filled) else np.nan,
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
    """Half-life latency L_50 (see cliffs.py). None if not profitable at the smallest latency."""
    return half_life_latency(table, col, drop)


def find_breakeven(table: pd.DataFrame, col: str = "net_base") -> float | None:
    """Break-even latency L_0 (see cliffs.py)."""
    return breakeven_latency(table, col)


def is_profitable_at_zero(table: pd.DataFrame, col: str = "net_base") -> bool:
    return profitable_at_min_latency(table, col)
