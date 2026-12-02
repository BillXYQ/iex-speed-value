#!/usr/bin/env python3
"""Python latency sweep of the stale-quote taker on parsed IEX + NASDAQ bbo data.

  python3 scripts/py_latency_sweep.py --date 20250303 \
      [--latencies 0,25,50,100,200,350,500,1000,2000,5000,10000] [--edges 1,2,3,4]

Reads {parsed_data_dir}/{iex,nasdaq}/DATE/SPY_bbo.parquet (Aditi's format). Writes
  {parsed_data_dir}/py_sweep/DATE/trades.parquet                 (gitignored)
  {parsed_data_dir}/py_sweep/DATE/points/                         (one cached run per grid point)

Resumable: each (latency, edge) run is cached as soon as it finishes, and the run stops
starting new points after --max-seconds; run the same command again to continue.
  results/py_sweep_DATE/sweep.csv, summary.md, pnl_vs_latency.png (small, committed)
Strategy: docs/strategy_spec.md; simplifications: src/research/backtest.py.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config  # noqa: E402
from src.research.backtest import (Params, add_fees, find_breakeven, find_cliff,  # noqa: E402
                                   is_profitable_at_zero, run, summarize)
from src.research.schema import load_table, validate_bbo  # noqa: E402

TEXT, TEXT2, GRID = "#191919", "#666666", "#e5e5e5"
# N is ordinal: one blue ramp, light -> dark (steps 250, 400, 550, 700)
RAMP = ["#84b9f3", "#338ced", "#1b64be", "#0e3d7e"]
SPEED_BUMP_US = 350


def plot(table, path, title, col="net_base", ylabel="net PnL after base fees ($)", zero_line=True,
         direct_labels=False):
    edges = sorted(table["min_edge_ticks"].unique())
    colors = RAMP[:len(edges)] if len(edges) <= len(RAMP) else [RAMP[-1]] * len(edges)
    fig, ax = plt.subplots(figsize=(7.5, 4), dpi=150)
    for n, c in zip(edges, colors):
        t = table[table["min_edge_ticks"] == n].sort_values("latency_us")
        ax.plot(t["latency_us"], t[col], color=c, linewidth=2, marker="o", markersize=5, label=f"N = {n}¢")
        # label at L = 0, where the lines are furthest apart (they converge at high L)
        if direct_labels:
            ax.annotate(f"N={n}¢", (t["latency_us"].iloc[0], t[col].iloc[0]), xytext=(6, 4),
                        textcoords="offset points", va="bottom", color=TEXT2, fontsize=8)
    if zero_line:
        ax.axhline(0, color=TEXT2, linewidth=1)
    lats = sorted(table["latency_us"].unique())
    ax.set_xscale("symlog", linthresh=25)
    ax.set_xlim(left=0, right=max(lats) * 1.15)
    ax.set_xticks(lats)
    # µs below 1 ms, ms from 1 ms; 500 left unlabelled so it doesn't run into 350 on the log axis
    ax.set_xticklabels(["" if x == 500 else f"{x:g}" if x < 1000 else f"{x / 1000:g} ms" for x in lats])
    ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
    ax.axvline(SPEED_BUMP_US, color=GRID, linewidth=1, linestyle="--")
    ax.set_title(title, loc="left", color=TEXT, fontsize=12, pad=10)
    ax.set_xlabel("reaction latency L (µs unless marked ms; the IEX order also waits the 350 µs speed bump)",
                  color=TEXT2)
    ax.set_ylabel(ylabel, color=TEXT2)
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=TEXT2)
    ax.legend(frameon=False, fontsize=8, labelcolor=TEXT2, title="min edge", title_fontsize=8)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--date", required=True, help="YYYYMMDD")
    p.add_argument("--latencies", default="0,25,50,100,200,350,500,1000,2000,5000,10000")
    p.add_argument("--edges", default="1,2,3,4")
    p.add_argument("--max-seconds", type=float, default=140, help="stop starting new grid points after this")
    p.add_argument("--quiet-us", type=float, default=1_000,
                   help="also report signals with no top-of-book update on either venue this long before")
    a = p.parse_args(argv)
    import time
    t0 = time.time()

    day = dt.datetime.strptime(a.date, "%Y%m%d").date()
    parsed = config.parsed_data_dir()
    books = {}
    for venue in ("iex", "nasdaq"):
        b = load_table(parsed / venue / a.date / "SPY_bbo.parquet", "bbo")
        rep = validate_bbo(b)
        print(f"{venue} bbo: {len(b):,} rows  validation: {rep}")
        if not rep.ok:
            sys.exit(f"{venue} bbo failed validation; stopping")
        books[venue] = b

    lats = [float(x) for x in a.latencies.split(",")]
    edges = [int(x) for x in a.edges.split(",")]
    tdir = parsed / "py_sweep" / a.date
    pdir = tdir / "points"
    pdir.mkdir(parents=True, exist_ok=True)
    import pandas as pd
    summaries, all_trades, last = [], [], 0.0
    for n in edges:
        for lat in lats:
            f = pdir / f"L{lat:g}_N{n}.parquet"
            if not f.exists():
                if time.time() - t0 + 1.5 * last > a.max_seconds:
                    print("time budget used; run the same command again to continue")
                    return
                t1 = time.time()
                t = add_fees(run(books["iex"], books["nasdaq"], day,
                                 Params(latency_us=float(lat), min_edge_ticks=int(n))), day)
                t.to_parquet(f.with_suffix(".tmp"), index=False)
                f.with_suffix(".tmp").rename(f)
                last = time.time() - t1
                print(f"  L = {lat:g} µs, N = {n}: {len(t)} trades ({last:.0f}s)", flush=True)
            t = pd.read_parquet(f)
            summaries.append({"latency_us": float(lat), "min_edge_ticks": int(n), **summarize(t)})
            all_trades.append(t.assign(latency_us=float(lat), min_edge_ticks=int(n)))
    table, trades = pd.DataFrame(summaries), pd.concat(all_trades, ignore_index=True)

    # busy vs. quiet: same runs, keeping only signals whose venues were both still beforehand
    import numpy as np
    w = int(a.quiet_us * 1_000)

    def quiet(t):
        t0 = t["t0_ns"].to_numpy("int64")
        ok = np.ones(len(t0), dtype=bool)
        for b in books.values():
            ts = b["ts_exch_ns"].to_numpy("int64")
            i = np.searchsorted(ts, t0, side="left") - 1
            ok &= (i < 0) | (t0 - ts[np.maximum(i, 0)] >= w)
        return ok
    quiet_rows = [{"latency_us": r["latency_us"], "min_edge_ticks": r["min_edge_ticks"],
                   **summarize(t[quiet(t)])}
                  for r, t in zip(summaries, all_trades)]
    quiet_table = pd.DataFrame(quiet_rows)
    trades.to_parquet(tdir / "trades.parquet", index=False)

    res = config.results_dir() / f"py_sweep_{a.date}"
    res.mkdir(parents=True, exist_ok=True)
    table.to_csv(res / "sweep.csv", index=False)
    quiet_table.to_csv(res / "sweep_quiet.csv", index=False)
    plot(table, res / "pnl_vs_latency.png", f"Stale-quote taker, SPY {day}: net PnL vs. latency")
    plot(table, res / "pnl_vs_latency_no_sec31.png", f"SPY {day}: net PnL, exchange fees only (no Section 31)",
         col="net_no_sec31", ylabel="net PnL, exchange fees only ($)")
    # fee-independent view: share of signals whose stale IEX quote is still there on arrival
    plot(table, res / "fill_rate_vs_latency.png", f"SPY {day}: share of signals filled vs. latency",
         col="fill_rate", ylabel="fill rate (filled / signals)", zero_line=False, direct_labels=False)

    lines = [f"# Python latency sweep, SPY {day}", "",
             "Strategy: docs/strategy_spec.md. Simplifications: src/research/backtest.py "
             "(top of book only, no market impact, IEX and NASDAQ clocks taken as comparable).", "",
             "Cliffs: L_50 = latency where net PnL halves vs. the smallest latency; L_0 = where it "
             "reaches zero (src/research/cliffs.py).", "",
             "| min edge N | base: L_50 / L_0 | no Section 31: L_50 / L_0 | zero fees: L_50 / L_0 |",
             "|---|---|---|---|"]
    for n in edges:
        t = table[table["min_edge_ticks"] == n]
        def fmt(col, t=t):
            if not is_profitable_at_zero(t, col):
                return "not profitable at L = 0"
            f = lambda c: "beyond grid" if c is None else f"{c:g} µs"  # noqa: E731
            return f"{f(find_cliff(t, col))} / {f(find_breakeven(t, col))}"
        lines.append(f"| {n}¢ | {fmt('net_base')} | {fmt('net_no_sec31')} | {fmt('net_zero')} |")
    cols = ["min_edge_ticks", "latency_us", "signals", "filled_orders", "fill_rate", "shares",
            "net_base", "net_iex_tier2", "net_no_sec31", "net_zero", "flattened", "hedge_missing",
            "hedge_short_share"]
    lines += ["", table[cols].to_markdown(index=False, floatfmt=".3f"), ""]
    qcols = ["min_edge_ticks", "latency_us", "signals", "filled_orders", "fill_rate", "net_base", "net_no_sec31"]
    sel = quiet_table[quiet_table["latency_us"].isin([0.0, 350.0, 1000.0])]
    lines += [f"## Quiet signals only ({a.quiet_us:g} µs)", "",
              f"Signals with no top-of-book update on NASDAQ or IEX in the {a.quiet_us:g} µs before (the "
              "same runs, filtered after the fact; full grid in sweep_quiet.csv).", "",
              sel[qcols].to_markdown(index=False, floatfmt=".3f"), ""]
    (res / "summary.md").write_text("\n".join(lines))
    print("\n".join(lines[:8 + len(edges)]))
    if table["hedge_missing"].sum():
        print(f"WARNING: {int(table['hedge_missing'].sum())} hedges had no NASDAQ price (counted as 0 PnL)")
    print(f"Wrote {res}")


if __name__ == "__main__":
    main()
