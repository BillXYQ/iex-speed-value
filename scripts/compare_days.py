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
    if sw.exists():
        s = pd.read_csv(sw)
        def at(n, lat, col):
            r = s[(s["min_edge_ticks"] == n) & (s["latency_us"] == lat)]
            return float(r[col].iloc[0]) if len(r) else np.nan
        row["taker signals N=1¢"] = at(1, 0.0, "signals")
        row["net $ N=3¢, L=0"] = at(3, 0.0, "net_base")
        row["net $ N=3¢, L=350µs"] = at(3, 350.0, "net_base")
        row["fill rate N=3¢: L=0 → 1 ms"] = f"{at(3, 0.0, 'fill_rate'):.2f} → {at(3, 1000.0, 'fill_rate'):.2f}"
    sq = RES / f"py_sweep_{d}" / "sweep_quiet.csv"
    if sq.exists():
        s = pd.read_csv(sq)
        r = s[(s["min_edge_ticks"] == 1) & (s["latency_us"] == 0.0)]
        row["quiet taker signals N=1¢"] = float(r["signals"].iloc[0]) if len(r) else np.nan
    sn = snipe.get(iso, {})
    row["improved quotes sniped"] = sn.get("share_sniped", np.nan)
    row["snipe peak (µs)"] = sn.get("peak_bin_us", np.nan)
    row["best-price lifetime peak (µs)"] = peak.get(iso, np.nan)
    return row


def lifetime_peaks() -> dict:
    p = RES / "iex_speed_bump_peak" / "summary.md"
    out = {}
    if p.exists():
        for m in re.finditer(r"\| (\d{4}-\d{2}-\d{2}) \| [\d,]+ \| (\d+)–\d+µs", p.read_text()):
            out[m.group(1)] = float(m.group(2))
    return out


def main() -> None:
    days = sorted({m.group(1) for p in RES.glob("quote_lags_2025*_min1") if (m := re.search(r"(\d{8})", p.name))})
    if not days:
        sys.exit("no results/quote_lags_2025*_min1 folders")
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
            return f"${v:,.2f}"
        return f"{v:,.0f}"
    lines = ["# Day comparison (SPY, 2025)", "",
             "Built by `scripts/compare_days.py` from the aggregate results in `results/` (no raw data). "
             "Shares are fractions shown as %. Sources per row: iex_bbo_D, quote_lags_D_min1 (all events and "
             "quiet = no top-of-book update on either venue in the 1 ms before), py_sweep_D (net $ after base "
             "fees, one day), iex_snipe_times, iex_speed_bump_peak.", "",
             "| | " + " | ".join(t.columns) + " |", "|---|" + "---|" * len(t.columns)]
    for k, r in t.iterrows():
        lines.append(f"| {k} | " + " | ".join(fmt(k, v) for v in r) + " |")
    (RES / "day_comparison.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
