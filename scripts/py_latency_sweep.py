#!/usr/bin/env python3
"""Python latency sweep of the stale-quote taker on parsed IEX + NASDAQ bbo data.

  python3 scripts/py_latency_sweep.py --date 20250303 \
      [--latencies 0,25,50,100,200,350,500,1000,2000] [--edges 1,2,3,4]

Reads {parsed_data_dir}/{iex,nasdaq}/DATE/SPY_bbo.parquet (Aditi's format). Writes
  {parsed_data_dir}/py_sweep/DATE/trades.parquet                 (gitignored)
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
from src.research.backtest import find_cliff, is_profitable_at_zero, sweep  # noqa: E402
from src.research.schema import load_table, validate_bbo  # noqa: E402

TEXT, TEXT2, GRID = "#191919", "#666666", "#e5e5e5"
# N is ordinal: one blue ramp, light -> dark (steps 250, 400, 550, 700)
RAMP = ["#84b9f3", "#338ced", "#1b64be", "#0e3d7e"]
SPEED_BUMP_US = 350


def plot(table, path, title, col="net_base"):
    edges = sorted(table["min_edge_ticks"].unique())
    colors = RAMP[:len(edges)] if len(edges) <= len(RAMP) else [RAMP[-1]] * len(edges)
    fig, ax = plt.subplots(figsize=(7.5, 4), dpi=150)
    for n, c in zip(edges, colors):
        t = table[table["min_edge_ticks"] == n].sort_values("latency_us")
        ax.plot(t["latency_us"], t[col], color=c, linewidth=2, marker="o", markersize=5, label=f"N = {n}¢")
        # label at L = 0, where the lines are furthest apart (they converge at high L)
        ax.annotate(f"N={n}¢", (t["latency_us"].iloc[0], t[col].iloc[0]), xytext=(6, 4),
                    textcoords="offset points", va="bottom", color=TEXT2, fontsize=8)
    ax.axhline(0, color=TEXT2, linewidth=1)
    lats = sorted(table["latency_us"].unique())
    ax.set_xscale("symlog", linthresh=25)
    ax.set_xlim(left=0, right=max(lats) * 1.15)
    ax.set_xticks(lats)
    ax.set_xticklabels([f"{x:g}" for x in lats])
    ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
    ax.axvline(SPEED_BUMP_US, color=GRID, linewidth=1, linestyle="--")
    ax.set_title(title, loc="left", color=TEXT, fontsize=12, pad=10)
    ax.set_xlabel("reaction latency L (µs, IEX order also waits the 350µs speed bump)", color=TEXT2)
    ax.set_ylabel("net PnL after base fees ($)", color=TEXT2)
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
    p.add_argument("--latencies", default="0,25,50,100,200,350,500,1000,2000")
    p.add_argument("--edges", default="1,2,3,4")
    a = p.parse_args(argv)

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
    table, trades = sweep(books["iex"], books["nasdaq"], day, lats, edges)

    tdir = parsed / "py_sweep" / a.date
    tdir.mkdir(parents=True, exist_ok=True)
    trades.to_parquet(tdir / "trades.parquet", index=False)

    res = config.results_dir() / f"py_sweep_{a.date}"
    res.mkdir(parents=True, exist_ok=True)
    table.to_csv(res / "sweep.csv", index=False)
    plot(table, res / "pnl_vs_latency.png", f"Stale-quote taker, SPY {day}: net PnL vs. latency")

    lines = [f"# Python latency sweep, SPY {day}", "",
             "Strategy: docs/strategy_spec.md. Simplifications: src/research/backtest.py "
             "(top of book only, no market impact, IEX and NASDAQ clocks taken as comparable).", "",
             "| min edge N | cliff (base fees) | cliff (zero fees) |", "|---|---|---|"]
    for n in edges:
        t = table[table["min_edge_ticks"] == n]
        def fmt(col, t=t):
            if not is_profitable_at_zero(t, col):
                return "not profitable at L = 0"
            c = find_cliff(t, col)
            return "none in grid" if c is None else f"{c:g} µs"
        lines.append(f"| {n}¢ | {fmt('net_base')} | {fmt('net_zero')} |")
    cols = ["min_edge_ticks", "latency_us", "signals", "filled_orders", "fill_rate", "shares",
            "net_base", "net_iex_tier2", "net_zero", "flattened"]
    lines += ["", table[cols].to_markdown(index=False, floatfmt=".3f"), ""]
    (res / "summary.md").write_text("\n".join(lines))
    print("\n".join(lines[:6 + len(edges)]))
    print(f"Wrote {res}")


if __name__ == "__main__":
    main()
