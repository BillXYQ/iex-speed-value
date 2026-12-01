#!/usr/bin/env python3
"""Compare one day before and after an intraday news time.

  python3 scripts/split_day.py --date 20250409 --at 13:18 --label "tariff-pause post on Truth Social"

Run after the day's other scripts (it reads their parsed outputs: IEX bbo, quote_lags
events, cached latency-sweep runs, snipe events). Rates are per hour because the two
parts differ in length. Writes results/split_YYYYMMDD/ with summary.md, summary.json and
day_profile.png (SPY price, takeable events and IEX spread in 5-minute buckets).
Only aggregates are written; the NASDAQ price line is a 1-minute aggregate.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config  # noqa: E402
from src.research import bbo_stats as st  # noqa: E402
from src.research.backtest import summarize as bt_summarize  # noqa: E402
from src.research.quote_lags import quiet_mask  # noqa: E402
from src.research.quote_lags import summarize as ql_summarize  # noqa: E402
from src.research.schema import PRICE_SCALE, load_table  # noqa: E402
from src.research.snipe import summarize as sn_summarize  # noqa: E402

NY = "America/New_York"
COLORS = ["#257de0", "#f47230"]  # before, after (categorical slots 1-2)
TEXT, TEXT2, GRID = "#191919", "#666666", "#e5e5e5"


def spread_median(bbo: pd.DataFrame) -> float:
    if len(bbo) < 2:
        return float("nan")
    cum = st.time_weighted_share(st.spread_ticks(bbo), bbo).sort_index().cumsum()
    return float(cum[cum >= 0.5].index[0]) if len(cum) else float("nan")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--date", required=True)
    p.add_argument("--at", required=True, help="HH:MM New York time")
    p.add_argument("--label", default="news")
    a = p.parse_args(argv)
    day = dt.datetime.strptime(a.date, "%Y%m%d").date()
    ts = lambda hhmm: pd.Timestamp(f"{day} {hhmm}", tz=NY).value  # noqa: E731
    t_open, t_cut, t_close = ts("09:30"), ts(a.at), ts("16:00")
    parts = {"before": (t_open, t_cut), "after": (t_cut, t_close)}
    hours = {k: (hi - lo) / 3.6e12 for k, (lo, hi) in parts.items()}
    parsed = config.parsed_data_dir()

    iex = st.regular_hours(load_table(parsed / "iex" / a.date / "SPY_bbo.parquet", "bbo"), day)
    ev = pd.read_parquet(parsed / "quote_lags" / a.date / "events_min1.parquet", dtype_backend="numpy_nullable")
    sn = pd.read_parquet(parsed / "snipe" / a.date / "improved_quotes.parquet")
    pts = parsed / "py_sweep" / a.date / "points"

    out = {}
    for k, (lo, hi) in parts.items():
        h = hours[k]
        b = iex[(iex["ts_exch_ns"] >= lo) & (iex["ts_exch_ns"] < hi)]
        e = ev[(ev["t0_ns"] >= lo) & (ev["t0_ns"] < hi)]
        s = sn[(sn["t_add_ns"] >= lo) & (sn["t_add_ns"] < hi)]
        resp = e[e["outcome"] == "responded"]
        ql = ql_summarize(e)
        qq = ql_summarize(e[quiet_mask(e, 1000)])
        row = {"hours": round(h, 2),
               "IEX spread median (¢)": spread_median(b),
               "IEX BBO updates per hour": len(b) / h,
               "NASDAQ moves exposing IEX per hour": len(e) / h,
               "crossed (takeable) per hour": float(e["crossed"].sum()) / h,
               "KM median lag µs (all)": ql.get("km_lag_us_p50", np.nan),
               "KM median lag µs (quiet 1 ms)": qq.get("km_lag_us_p50", np.nan),
               "quiet share": float(quiet_mask(e, 1000).mean()) if len(e) else np.nan,
               "sniped share of responses": float((resp["resp_label"] == "executed").mean()) if len(resp) else np.nan,
               "moved-1-tick share of responses": float((resp["resp_label"] == "shift_one_tick").mean())
               if len(resp) else np.nan}
        for n in (1, 3):
            f = pts / f"L0_N{n}.parquet"
            if f.exists():
                t = pd.read_parquet(f)
                t = t[(t["t0_ns"] >= lo) & (t["t0_ns"] < hi)]
                smy = bt_summarize(t)
                row[f"taker signals per hour, N={n}¢, L=0"] = smy["signals"] / h
                row[f"net $ after base fees, N={n}¢, L=0"] = smy["net_base"]
        ss = sn_summarize(s, step_us=20)
        row["improved quotes per hour"] = len(s) / h
        row["improved quotes sniped"] = ss.get("share_sniped", np.nan)
        row["sniped within 1 ms"] = ss.get("sniped_within_1000us", np.nan)
        row["snipe peak (µs)"] = ss.get("peak_bin_us", np.nan)
        out[k] = row

    res = config.results_dir() / f"split_{a.date}"
    res.mkdir(parents=True, exist_ok=True)
    (res / "summary.json").write_text(json.dumps({"at": a.at, "label": a.label, **out}, indent=2, default=float))

    # day profile in 5-minute buckets
    nas = st.regular_hours(load_table(parsed / "nasdaq" / a.date / "SPY_bbo.parquet", "bbo"), day)
    mid = (nas["bid_px"].astype("float64") + nas["ask_px"].astype("float64")) / 2 / PRICE_SCALE
    idx = pd.to_datetime(nas["ts_exch_ns"].to_numpy("int64"), utc=True).tz_convert(NY)
    price = pd.Series(mid.to_numpy(), index=idx).resample("1min").last()
    cr = ev
    cr_idx = pd.to_datetime(cr["t0_ns"].to_numpy("int64"), utc=True).tz_convert(NY)
    crossed5 = pd.Series(cr["crossed"].to_numpy(dtype=float), index=cr_idx).resample("5min").sum()
    exposed5 = pd.Series(1.0, index=cr_idx).resample("5min").sum()
    bucket = pd.to_datetime(iex["ts_exch_ns"].to_numpy("int64"), utc=True).tz_convert(NY).floor("5min")
    spread = pd.Series({k: spread_median(g) for k, g in iex.groupby(bucket)}).sort_index()  # time-weighted
    cut = pd.Timestamp(f"{day} {a.at}", tz=NY)
    fig, axes = plt.subplots(4, 1, figsize=(8, 8), sharex=True)
    series = [(price, "SPY price (NASDAQ mid, $)", "line"),
              (exposed5, "NASDAQ moves exposing IEX, per 5 min", "bar"),
              (crossed5, "takeable (crossed) events, per 5 min", "bar"),
              (spread, "IEX spread, time-weighted median per 5 min (¢, log scale)", "line")]
    for ax, (srs, title, kind) in zip(axes, series):
        before = srs[srs.index < cut]
        after = srs[srs.index >= cut]
        for part, color in ((before, COLORS[0]), (after, COLORS[1])):
            if kind == "bar":
                ax.bar(part.index, part.values, width=pd.Timedelta(minutes=4.2), align="edge", color=color)
            else:
                ax.plot(part.index, part.values, color=color, linewidth=1.8)
        ax.axvline(cut, color=TEXT2, linewidth=1, linestyle="--")
        ax.set_title(title, loc="left", color=TEXT, fontsize=10, pad=4)
        ax.grid(True, axis="y", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        for sp in ("left", "bottom"):
            ax.spines[sp].set_color(GRID)
        ax.tick_params(colors=TEXT2, labelsize=8)
    axes[-1].set_yscale("log")
    axes[0].text(cut, axes[0].get_ylim()[1], f" {a.at} {a.label}", color=TEXT2, fontsize=8, va="top")
    import matplotlib.dates as mdates
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M", tz=NY))
    fig.suptitle(f"SPY {day}: before (blue) and after (orange) {a.at} New York", x=0.01, ha="left",
                 color=TEXT, fontsize=12)
    fig.tight_layout()
    fig.savefig(res / "day_profile.png", dpi=150)
    plt.close(fig)

    def fmt(name, v):
        if v != v:
            return ""
        if "share" in name or name in ("improved quotes sniped", "sniped within 1 ms"):
            return f"{v:.1%}"
        if name.startswith("net $"):
            return f"${v:,.2f}"
        return f"{v:,.1f}" if name == "hours" else f"{v:,.0f}"
    lines = [f"# SPY {day}: before vs. after {a.at} New York ({a.label})", "",
             "Same definitions as the per-day results (quote_lags, py_sweep at L = 0, snipe_times); rates per "
             "hour because the two parts differ in length. Built by `scripts/split_day.py`.", "",
             f"| | before ({'09:30'}–{a.at}) | after ({a.at}–16:00) |", "|---|---|---|"]
    for k in out["before"]:
        lines.append(f"| {k} | {fmt(k, out['before'][k])} | {fmt(k, out['after'][k])} |")
    lines += ["", "![](day_profile.png)", ""]
    (res / "summary.md").write_text("\n".join(lines))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
