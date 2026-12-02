#!/usr/bin/env python3
"""One table comparing the days we have, built from the aggregate results in results/.

  python3 scripts/compare_days.py

Reads results/{iex_bbo_D, quote_lags_D_min1, py_sweep_D}/ for every 2025 day found, plus
results/iex_snipe_times and results/iex_speed_bump_peak; writes results/day_comparison.md.
Needs no raw or parsed data (aggregates only), so it runs anywhere.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.research.cliffs import breakeven_latency, half_life_latency  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "results"
CALM = {"20250212": "calm", "20250219": "calm", "20250310": "medium",
        "20250404": "volatile", "20250407": "volatile", "20250409": "volatile"}
NOTES = {"20250212": "CPI day", "20250219": "S&P record close", "20250310": "S&P −2.7%",
         "20250404": "S&P −6.0%", "20250407": "−5% to +3% intraday, VIX 60", "20250409": "tariff pause, S&P +9.5%"}


def _read_json(p: Path):
    return json.loads(p.read_text()) if p.exists() else {}


def day_row(d: str, snipe: dict, peak: dict) -> dict:
    iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    row = {"day": iso, "type": CALM.get(d, ""), "note": NOTES.get(d, "")}
    b = _read_json(RES / f"iex_bbo_{d}" / "summary.json").get("summary", {})
    row["IEX spread median (¢)"] = b.get("spread_cents_median", np.nan)
    row["IEX BBO updates/min"] = b.get("updates_per_minute", np.nan)
    q = _read_json(RES / f"quote_lags_{d}_min1" / "summary.json")
    allv = q.get("all events", {})
    quiet = next((v for k, v in q.items() if k.startswith("quiet")), {})
    row["NASDAQ moves exposing IEX"] = allv.get("events", np.nan)
    row["crossed (takeable)"] = allv.get("crossed_events", np.nan)
    row["KM median lag µs (all)"] = allv.get("km_lag_us_p50", np.nan)
    row["KM median lag µs (quiet 1 ms)"] = quiet.get("km_lag_us_p50", np.nan)
    row["quiet share"] = quiet.get("events", np.nan) / allv["events"] if allv.get("events") else np.nan
    tg = RES / f"quote_lags_{d}_min1" / "timing_by_group.csv"
    if tg.exists():
        t = pd.read_csv(tg, index_col=0)
        n = t["n"].sum()
        row["sniped share of responses"] = float(t.loc[t.index.str.startswith("executed"), "n"].sum() / n)
        row["moved-1-tick share"] = float(t.loc[t.index.str.startswith("level moved"), "n"].sum() / n)
    sw = RES / f"py_sweep_{d}" / "sweep.csv"
    sq = RES / f"py_sweep_{d}" / "sweep_quiet.csv"
    if sw.exists():
        s = pd.read_csv(sw)
        q3 = pd.read_csv(sq) if sq.exists() else pd.DataFrame(columns=s.columns)

        def at(tab, n, lat, col):
            r = tab[(tab["min_edge_ticks"] == n) & (tab["latency_us"] == lat)]
            return float(r[col].iloc[0]) if len(r) else np.nan
        n3 = s[s["min_edge_ticks"] == 3]
        row["taker signals N=1¢"] = at(s, 1, 0.0, "signals")
        row["taker signals N=3¢"] = at(s, 3, 0.0, "signals")
        for lat, lab in ((0.0, "L=0"), (350.0, "L=350µs"), (2000.0, "L=2 ms"), (10000.0, "L=10 ms")):
            row[f"net $ N=3¢, {lab}"] = at(s, 3, lat, "net_base")
        row["fill rate N=3¢: L=0 → 2 ms → 10 ms"] = " → ".join(
            f"{at(s, 3, lat, 'fill_rate'):.2f}" for lat in (0.0, 2000.0, 10000.0))
        enough = at(s, 3, 0.0, "signals") >= 10
        fh = half_life_latency(n3, "fill_rate")
        row["fill rate halves by, N=3¢ (µs)"] = ("too few trades" if not enough else
                                               fh if fh is not None else "beyond grid")
        if enough:
            l50, l0 = half_life_latency(n3), breakeven_latency(n3)
            row["net $ cliff N=3¢: L_50 / L_0"] = (f"{l50:,.0f} / " if l50 else "beyond grid / ") + (
                f"{l0:,.0f} µs" if l0 else "beyond grid")
        else:
            row["net $ cliff N=3¢: L_50 / L_0"] = "too few trades"
        allnet = at(s, 3, 0.0, "net_base")
        qn = at(q3, 3, 0.0, "net_base")
        row["quiet share of net $, N=3¢, L=0"] = (0.0 if qn != qn else qn) / allnet if allnet > 0 else np.nan
        row["quiet taker signals N=1¢"] = at(q3, 1, 0.0, "signals") if len(q3) else 0.0
    sn = snipe.get(iso, {})
    row["improved quotes sniped"] = sn.get("share_sniped", np.nan)
    row["snipe peak (µs)"] = sn.get("peak_bin_us", np.nan)
    row["best-price lifetime peak (µs)"] = peak.get(iso, np.nan)
    return row


def by_type(days: list[str], n: int = 3) -> list[str]:
    """Q4 pooled by day type: sums over the days of each type (N fixed, base fees)."""
    lats = [0.0, 350.0, 2000.0, 5000.0, 10000.0]
    rows = []
    for typ in ("calm", "medium", "volatile"):
        ds = [d for d in days if CALM.get(d) == typ and (RES / f"py_sweep_{d}" / "sweep.csv").exists()]
        if not ds:
            continue
        s = pd.concat([pd.read_csv(RES / f"py_sweep_{d}" / "sweep.csv") for d in ds])
        s = s[(s["min_edge_ticks"] == n) & s["latency_us"].isin(lats)].groupby("latency_us")[
            ["signals", "filled_orders", "net_base"]].sum()
        qs = [RES / f"py_sweep_{d}" / "sweep_quiet.csv" for d in ds]
        q = pd.concat([pd.read_csv(f) for f in qs if f.exists()] or [pd.DataFrame(columns=["min_edge_ticks", "latency_us", "net_base"])])
        q = q[(q["min_edge_ticks"] == n) & (q["latency_us"] == 0.0)]["net_base"].sum()
        net = [s.loc[lat, "net_base"] if lat in s.index else np.nan for lat in lats]
        fr = [s.loc[lat, "filled_orders"] / s.loc[lat, "signals"] if lat in s.index and s.loc[lat, "signals"] else np.nan
              for lat in lats]
        money = lambda v: "" if v != v else (f"−${-v:,.2f}" if v < 0 else f"${v:,.2f}")  # noqa: E731
        quiet = f"{q / net[0]:.1%}" if net[0] and net[0] > 0 else "–"
        rows.append(f"| {typ} | {len(ds)} | {int(s.loc[0.0, 'signals']) if 0.0 in s.index else ''} | "
                    + " | ".join(money(v) for v in net) + " | "
                    + " → ".join(f"{v:.2f}" for v in fr) + f" | {quiet} |")
    if not rows:
        return []
    return ["", f"## Q4 by day type (N = {n}¢, base fees, summed over the days of each type)", "",
            "Net $ at L = 0 / 350 µs / 2 ms / 5 ms / 10 ms; fill rate = filled orders / signals, pooled. "
            "Quiet share = net $ from signals with no top-of-book update on either venue in the 1 ms before, at L = 0.",
            "", "| type | days | signals | net L=0 | net 350 µs | net 2 ms | net 5 ms | net 10 ms | fill rate (same L) | quiet share |",
            "|---|---|---|---|---|---|---|---|---|---|", *rows]


def lifetime_peaks() -> dict:
    p = RES / "iex_speed_bump_peak" / "summary.md"
    out = {}
    if p.exists():
        for m in re.finditer(r"\| (\d{4}-\d{2}-\d{2}) \| [\d,]+ \| (\d+)–\d+µs", p.read_text()):
            out[m.group(1)] = float(m.group(2))
    return out


def main() -> None:
    days = sorted({m.group(1) for g in ("quote_lags_2025*_min1", "py_sweep_2025*")
                   for p in RES.glob(g) if (m := re.search(r"(\d{8})", p.name))})
    if not days:
        sys.exit("no results/quote_lags_2025*_min1 or py_sweep_2025* folders")
    snipe = _read_json(RES / "iex_snipe_times" / "summary.json")
    rows = [day_row(d, snipe, lifetime_peaks()) for d in days]
    t = pd.DataFrame(rows).set_index("day").T

    def fmt(name, v):
        if isinstance(v, str):
            return v
        if v != v:
            return ""
        if "share" in name or name == "improved quotes sniped":
            return f"{v:.1%}"
        if name.startswith("net $"):
            return f"−${-v:,.2f}" if v < 0 else f"${v:,.2f}"
        return f"{v:,.0f}"
    lines = ["# Day comparison (SPY, 2025)", "",
             "Built by `scripts/compare_days.py` from the aggregate results in `results/` (no raw data). "
             "Shares are fractions shown as %. Sources per row: iex_bbo_D, quote_lags_D_min1 (all events and "
             "quiet = no top-of-book update on either venue in the 1 ms before), py_sweep_D (net $ after base "
             "fees, one day), iex_snipe_times, iex_speed_bump_peak.", "",
             "| | " + " | ".join(t.columns) + " |", "|---|" + "---|" * len(t.columns)]
    for k, r in t.iterrows():
        lines.append(f"| {k} | " + " | ".join(fmt(k, v) for v in r) + " |")
    lines += by_type(days)
    (RES / "day_comparison.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
