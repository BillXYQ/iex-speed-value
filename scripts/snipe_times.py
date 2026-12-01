#!/usr/bin/env python3
"""How long an improved IEX quote rests before another trader trades against it, per day.

  python3 scripts/snipe_times.py --dates 20220801 20250212 20250407

Needs the IEX bbo, levels and trades tables of each day (scripts/iex_deep_extract.py).
Writes results/iex_snipe_times/: summary.md, summary.json, counts.json (10 µs histogram of
snipe times, 0-3000 µs), snipe_hist.png, sniped_within.png. IEX data only.
See src/research/snipe.py for the event and outcome definitions.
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

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config  # noqa: E402
from src.research import bbo_stats as st  # noqa: E402
from src.research.schema import load_table  # noqa: E402
from src.research.snipe import improved_quotes, summarize  # noqa: E402

COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600"]  # categorical slots 1-4, fixed order
TEXT, TEXT2, GRID = "#191919", "#666666", "#e5e5e5"
STEP, MAX_US = 10, 3_000   # stored histogram
PLOT_STEP = 20             # plotted (and peak-search) bins: a few hundred snipes a day is noisy at 10 µs
OUTBOUND_US = {"2022": 37, "2025": 0}  # CLAUDE.md / docs/latency_timeline.md


def _style(ax, title, xlabel, ylabel):
    ax.set_title(title, loc="left", color=TEXT, fontsize=12, pad=10)
    ax.set_xlabel(xlabel, color=TEXT2)
    ax.set_ylabel(ylabel, color=TEXT2)
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=TEXT2)


def plot_bars(per_day: dict, sums: dict, res: Path) -> None:
    """The professor's histogram: one bar panel per day, shared axes, so the shape can be
    compared day by day. Bars = share of that day's snipes in each bin."""
    days = list(per_day)
    for name, edges, xlog, xlabel in (
            ("snipe_bars.png", np.arange(0, 1_500 + PLOT_STEP, PLOT_STEP), False,
             "time from the improved quote to the first trade against it (µs)"),
            ("snipe_bars_log.png", np.logspace(1, 6, 51), True,
             "time from the improved quote to the first trade against it (µs, log scale)")):
        fig, axes = plt.subplots(len(days), 1, figsize=(8, 1.7 * len(days) + 0.8), sharex=True, sharey=True,
                                 squeeze=False)
        for ax, label, color in zip(axes[:, 0], days, COLORS):
            s = per_day[label]["snipe_us"].dropna().to_numpy()
            h, _ = np.histogram(s, bins=edges)
            share = h / max(len(s), 1) * 100
            ax.bar(edges[:-1], share, width=np.diff(edges), align="edge", color=color,
                   edgecolor="white", linewidth=0.6)
            ax.axvline(350, color=TEXT2, linewidth=1, linestyle="--")
            sm = sums[label]
            ax.text(0.01, 0.95, f"{label}: {len(s):,} snipes ({sm['share_sniped']:.1%} of {sm['improvements']:,} "
                    f"improved quotes)", transform=ax.transAxes, ha="left", va="top", fontsize=8.5, color=TEXT,
                    bbox={"facecolor": "white", "edgecolor": "none", "pad": 1.5})
            for sp in ("top", "right"):
                ax.spines[sp].set_visible(False)
            for sp in ("left", "bottom"):
                ax.spines[sp].set_color(GRID)
            ax.tick_params(colors=TEXT2, labelsize=8)
            ax.grid(True, axis="y", color=GRID, linewidth=0.8)
            ax.set_axisbelow(True)
            if xlog:
                ax.set_xscale("log")
        axes[0, 0].set_title("IEX SPY: histogram of snipe times, one panel per day (dashed: 350 µs speed bump)",
                             loc="left", color=TEXT, fontsize=11, pad=8)
        axes[-1, 0].set_xlabel(xlabel, color=TEXT2)
        fig.text(0.01, 0.5, "% of the day's snipes per bin", rotation=90, va="center", color=TEXT2, fontsize=9)
        fig.tight_layout(rect=(0.03, 0, 1, 1))
        fig.savefig(res / name, dpi=150)
        plt.close(fig)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dates", nargs="+", required=True)
    a = p.parse_args(argv)
    parsed = config.parsed_data_dir()
    sums, counts, per_day = {}, {}, {}
    for d in a.dates:
        day = dt.datetime.strptime(d, "%Y%m%d").date()
        base = parsed / "iex" / d
        bbo = st.regular_hours(load_table(base / "SPY_bbo.parquet", "bbo"), day)
        levels = load_table(base / "SPY_levels.parquet", "levels")
        trades = load_table(base / "SPY_trades.parquet", "trades")
        ev = improved_quotes(bbo, levels, trades)
        out = parsed / "snipe" / d
        out.mkdir(parents=True, exist_ok=True)
        ev.to_parquet(out / "improved_quotes.parquet", index=False)
        label = day.isoformat()
        sums[label] = summarize(ev, step_us=PLOT_STEP)
        s = ev["snipe_us"].dropna().to_numpy()
        h, _ = np.histogram(s, bins=np.arange(0, MAX_US + STEP, STEP))
        counts[label] = {"sniped": int(len(s)), "improvements": int(len(ev)), "counts_10us_0_3000": h.tolist()}
        per_day[label] = ev
        print(f"{label}: {sums[label]}")

    res = config.results_dir() / "iex_snipe_times"
    res.mkdir(parents=True, exist_ok=True)
    (res / "summary.json").write_text(json.dumps(sums, indent=2))
    (res / "counts.json").write_text(json.dumps(counts))

    # histogram of snipe times: share of each day's snipes per 10 µs
    plt.rcParams.update({"font.size": 10, "figure.dpi": 150})
    fig, ax = plt.subplots(figsize=(8, 3.8))
    k = PLOT_STEP // STEP
    centers = np.arange(0, MAX_US, PLOT_STEP) + PLOT_STEP / 2
    for (label, c), color in zip(counts.items(), COLORS):
        h = np.asarray(c["counts_10us_0_3000"], float).reshape(-1, k).sum(axis=1)
        share = h / max(c["sniped"], 1) * 100
        pk = sums[label].get("peak_bin_us", np.nan)
        delay = OUTBOUND_US.get(label[:4])
        tag = f"{label}: {c['sniped']:,} snipes, peak {pk:.0f}–{pk + PLOT_STEP:.0f}µs" + (
            f" (outbound delay {delay}µs)" if delay is not None else "")
        ax.plot(centers, share, color=color, linewidth=2, label=tag)
    ax.axvline(350, color=TEXT2, linewidth=1, linestyle="--")
    ax.set_xlim(0, 1_500)
    ax.set_ylim(0, None)
    ax.text(340, ax.get_ylim()[1] * 0.97, "350µs\nspeed bump", color=TEXT2, fontsize=9, va="top", ha="right")
    _style(ax, "IEX SPY: time from an improved quote to the first trade against it",
           "time since the improved best price appeared (µs, DEEP event time)",
           f"% of the day's snipes per {PLOT_STEP}µs")
    ax.legend(frameon=False, loc="upper right", fontsize=8, labelcolor=TEXT)
    fig.tight_layout()
    fig.savefig(res / "snipe_hist.png")
    plt.close(fig)

    # share of all improved quotes sniped within L (other outcomes compete)
    fig, ax = plt.subplots(figsize=(8, 3.8))
    grid = np.logspace(1, 5, 200)
    for (label, ev), color in zip(per_day.items(), COLORS):
        s = np.sort(ev["snipe_us"].dropna().to_numpy())
        ax.plot(grid, np.searchsorted(s, grid, side="right") / max(len(ev), 1) * 100, color=color,
                linewidth=2, label=label)
    ax.axvline(350, color=TEXT2, linewidth=1, linestyle="--")
    ax.set_xscale("log")
    ax.set_ylim(0, None)
    _style(ax, "IEX SPY: share of improved quotes sniped within L", "L (µs, log scale)", "% of improved quotes")
    ax.legend(frameon=False, loc="upper left", fontsize=9, labelcolor=TEXT)
    fig.tight_layout()
    fig.savefig(res / "sniped_within.png")
    plt.close(fig)

    plot_bars(per_day, sums, res)

    keys = ["improvements", "sniped", "share_sniped", "share_outbid", "share_withdrawn", "share_censored",
            "sniped_within_350us", "sniped_within_500us", "sniped_within_1000us", "sniped_within_10000us",
            "snipe_us_p10", "snipe_us_p50", "share_of_snipes_under_350us", "peak_bin_us"]

    def fmt(x):
        return f"{x:,}" if isinstance(x, int) else ("" if x != x else f"{x:,.3f}")
    lines = ["# Improved IEX quotes: time until another trader trades against them", "",
             "Event: the IEX SPY best bid (ask) moves to a better price (a new best price is added). Outcome, "
             "whichever comes first while it is still the best: sniped (a trade at that price that also "
             "reduces the displayed size there), outbid, withdrawn, or censored. Regular hours, DEEP event "
             "time. Definitions: `src/research/snipe.py`. Professor's suggestion: a speed measure from IEX "
             "data alone, since a trader reacting to IEX's own quote must pass the 350 µs inbound delay. "
             "With DEEP only we can't tell new orders from modifies (needs DEEP+).", "",
             "| | " + " | ".join(sums) + " |", "|---|" + "---|" * len(sums)]
    for k in keys:
        lines.append(f"| {k} | " + " | ".join(fmt(sums[d].get(k, float('nan'))) for d in sums) + " |")
    lines += ["", "Histograms (one panel per day, same axes): `snipe_bars.png` (first 1.5 ms, 20 µs bins) and "
              "`snipe_bars_log.png` (all snipes, log-spaced bins from 10 µs to 1 s).",
              "", "![](snipe_bars.png)", "![](snipe_bars_log.png)"]
    lines += ["", f"sniped_within_L = share of all improved quotes traded against within L µs. Peak = busiest "
              f"{PLOT_STEP} µs bin in 380–650 µs (only a few hundred snipes fall below 1 ms on a calm day, so "
              "the calm-day peaks are noisy).", "", "![](snipe_hist.png)", "![](sniped_within.png)", ""]
    (res / "summary.md").write_text("\n".join(lines))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
