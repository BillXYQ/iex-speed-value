#!/usr/bin/env python3
"""Q1/Q2: IEX's response to NASDAQ moves that leave an IEX quote exposed, for one day.

  python3 scripts/quote_lags.py --date 20250303 [--min-move 1] [--window-us 5000]

Reads {parsed_data_dir}/{nasdaq,iex}/DATE/SPY_bbo.parquet. If the IEX DEEP+
SPY_orders.parquet exists, responses are attributed to order events (D-Limit
reprice / cancel / execution ...) via src/research/order_fates.py. Writes
  {parsed_data_dir}/quote_lags/DATE/events.parquet                (gitignored)
  results/quote_lags_DATE/summary.md, summary.json, fast_slow.csv, lag_histogram.png
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config  # noqa: E402
from src.research.nbbo import build_nbbo  # noqa: E402
from src.research.order_fates import label_events  # noqa: E402
from src.research.quote_lags import SPEED_BUMP_US, attribute, fast_slow_table, find_events, summarize  # noqa: E402
from src.research.schema import load_table, validate_bbo, validate_orders  # noqa: E402

NY = ZoneInfo("America/New_York")
BLUE, TEXT, TEXT2, GRID = "#257de0", "#191919", "#666666", "#e5e5e5"


def plot_hist(lags_us: np.ndarray, window_us: float, path: Path, title: str) -> None:
    fig, ax = plt.subplots(figsize=(7.5, 3.8), dpi=150)
    lo = max(1.0, float(np.nanmin(lags_us[lags_us > 0])) if (lags_us > 0).any() else 1.0)
    bins = np.logspace(np.log10(lo), np.log10(window_us), 60)
    ax.hist(lags_us[lags_us > 0], bins=bins, color=BLUE, edgecolor="white", linewidth=0.5)
    ax.set_xscale("log")
    ax.axvline(SPEED_BUMP_US, color=TEXT2, linewidth=1, linestyle="--")
    ax.text(SPEED_BUMP_US / 1.08, ax.get_ylim()[1] * 0.97, "350µs speed bump", color=TEXT2, fontsize=9,
            va="top", ha="right")
    ax.set_title(title, loc="left", color=TEXT, fontsize=12, pad=10)
    ax.set_xlabel("lag from NASDAQ move to IEX quote leaving the stale price (µs, log scale)", color=TEXT2)
    ax.set_ylabel("events", color=TEXT2)
    ax.grid(True, axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=TEXT2)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--date", required=True, help="YYYYMMDD")
    p.add_argument("--min-move", type=int, default=1, help="minimum NASDAQ move in ticks (cents)")
    p.add_argument("--window-us", type=float, default=5_000)
    a = p.parse_args(argv)

    d = dt.datetime.strptime(a.date, "%Y%m%d").date()
    parsed = config.parsed_data_dir()
    books = {}
    for venue in ("nasdaq", "iex"):
        b = load_table(parsed / venue / a.date / "SPY_bbo.parquet", "bbo")
        rep = validate_bbo(b)
        print(f"{venue} bbo: {len(b):,} rows  validation: {rep}")
        if not rep.ok:
            sys.exit(f"{venue} bbo failed validation; stopping")
        books[venue] = b

    lo = int(dt.datetime.combine(d, dt.time(9, 30), NY).timestamp() * 1e9)
    hi = int(dt.datetime.combine(d, dt.time(16, 0), NY).timestamp() * 1e9)
    ev = find_events(books["nasdaq"], books["iex"], min_move_ticks=a.min_move,
                     window_us=a.window_us, start_ns=lo, end_ns=hi)

    orders_path = parsed / "iex" / a.date / "SPY_orders.parquet"
    attributed = orders_path.exists()
    if attributed:
        orders = load_table(orders_path, "orders")
        rep = validate_orders(orders)
        print(f"iex orders: {len(orders):,} rows  validation: {rep}")
        if rep.ok:
            lab = label_events(orders, build_nbbo([books["iex"], books["nasdaq"]]))
            ev = attribute(ev, lab)
        else:
            attributed = False

    out_dir = parsed / "quote_lags" / a.date
    out_dir.mkdir(parents=True, exist_ok=True)
    ev.to_parquet(out_dir / f"events_min{a.min_move}.parquet", index=False)

    res = config.results_dir() / f"quote_lags_{a.date}_min{a.min_move}"
    res.mkdir(parents=True, exist_ok=True)
    s = summarize(ev)
    s_crossed = summarize(ev[ev["crossed"]])
    (res / "summary.json").write_text(json.dumps({"all": s, "crossed": s_crossed}, indent=2))
    lags = ev.loc[ev["outcome"] == "responded", "lag_us"].to_numpy()
    if len(lags):
        plot_hist(lags, a.window_us, res / "lag_histogram.png",
                  f"IEX SPY {d}: response to NASDAQ moves ≥ {a.min_move}¢")
    fs = fast_slow_table(ev)
    if not fs.empty:
        fs.to_csv(res / "fast_slow.csv")

    def fmt(x):
        return f"{x:,.1f}" if isinstance(x, float) else f"{x:,}"
    lines = [f"# IEX response to NASDAQ moves, SPY {d}", "",
             f"Events: NASDAQ best bid falls (ask rises) by ≥ {a.min_move}¢ and leaves IEX's best bid (ask) "
             f"above (below) it. Window {a.window_us:g} µs, 09:30–16:00 New York time. Lags use each "
             "exchange's own timestamps; see src/research/quote_lags.py for definitions.", "",
             "| | all events | crossed (takeable) |", "|---|---|---|"]
    for k in s:
        lines.append(f"| {k} | {fmt(s[k])} | {fmt(s_crossed.get(k, 0))} |")
    if not fs.empty:
        lines += ["", "## Who moved the exposed quote (share of responses)", "",
                  fs.to_markdown(floatfmt=".3f")]
    elif not attributed:
        lines += ["", "No DEEP+ orders table for this day, so responses are not attributed."]
    (res / "summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"Wrote {res}")


if __name__ == "__main__":
    main()
