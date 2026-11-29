"""Latency 'cliff' measures shared by the Python backtest and the Strategy Studio evaluation.

Two numbers, because one is not enough on a coarse or noisy grid:
  * half-life latency L_50: smallest latency where net PnL is <= 50% of its value at the
    smallest latency in the grid;
  * break-even latency L_0: smallest latency where net PnL is <= 0.
Both are None if the strategy is not profitable at the smallest latency (there is no
cliff to fall off) or if the grid never gets that far. Report the fill-rate curve too:
it does not depend on fees and is smoother than PnL.
"""

from __future__ import annotations

import pandas as pd


def _first_at_or_below(table: pd.DataFrame, col: str, threshold_of_base) -> float | None:
    t = table.sort_values("latency_us")
    if t.empty:
        return None
    base = t[col].iloc[0]
    if not base > 0:
        return None
    thr = threshold_of_base(base)
    hit = t[(t["latency_us"] > t["latency_us"].iloc[0]) & (t[col] <= thr)]
    return float(hit["latency_us"].iloc[0]) if len(hit) else None


def half_life_latency(table: pd.DataFrame, col: str = "net_base", drop: float = 0.5) -> float | None:
    return _first_at_or_below(table, col, lambda b: b * drop)


def breakeven_latency(table: pd.DataFrame, col: str = "net_base") -> float | None:
    return _first_at_or_below(table, col, lambda b: 0.0)


def profitable_at_min_latency(table: pd.DataFrame, col: str = "net_base") -> bool:
    t = table.sort_values("latency_us")
    return bool(len(t)) and t[col].iloc[0] > 0
