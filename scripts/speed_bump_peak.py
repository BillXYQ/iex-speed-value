#!/usr/bin/env python3
"""Where does the 'speed bump + reaction time' peak in IEX best-price lifetimes sit,
and does it move between days (e.g. before/after IEX's 2024 data center migration,
which removed the 37µs outbound delay)?

  # on the machine with the parsed data (event-time BBO from scripts/iex_deep_extract.py)
  python3 scripts/speed_bump_peak.py --dates 20220801 20250212 --save-counts counts.json
  # anywhere, from the saved aggregate counts
  python3 scripts/speed_bump_peak.py --from-counts counts.json

Writes results/iex_speed_bump_peak/: counts.json (5µs histogram of best bid and ask
lifetimes, 0-1000µs, regular hours), peak.png, summary.md. Only IEX aggregates.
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

BIN_US, MAX_US = 5, 1000
COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600"]  # categorical slots 1-4, fixed order
TEXT, TEXT2, GRID = "#191919", "#666666", "#e5e5e5"
OUTBOUND_DELAY_US = {"2022": 37, "2025": 0}  # CLAUDE.md latency table


def counts_for(date_str: str) -> dict:
    from src.research import bbo_stats as st
    from src.research.schema import load_table
    b = load_table(config.parsed_data_dir() / "iex" / date_str / "SPY_bbo.parquet", "bbo")
    b = st.regular_hours(b, dt.datetime.strptime(date_str, "%Y%m%d").date())
    life = np.concatenate([st.price_lifetimes_us(b, s)["lifetime_us"].to_numpy() for s in ("bid", "ask")])
    h, _ = np.histogram(life, bins=np.arange(0, MAX_US + 1, BIN_US))
    return {"n": int(len(life)), "counts_5us_0_1000": h.tolist()}


def peak(counts: np.ndarray, lo_us: int = 380, hi_us: int = 650) -> tuple[float, float, float]:
    """(peak bin start, excess share of all runs inside lo-hi, baseline per bin)."""
    edges = np.arange(0, MAX_US, BIN_US)
    win = (edges >= lo_us) & (edges < hi_us)
    flank = ((edges >= lo_us - 60) & (edges < lo_us)) | ((edges >= hi_us) & (edges < hi_us + 60))
    base = float(np.median(counts[flank]))
    k = int(np.flatnonzero(win)[counts[win].argmax()])
    return float(edges[k]), float((counts[win] - base).clip(0).sum()), base


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--dates", nargs="+", help="YYYYMMDD with SPY_bbo.parquet in parsed_data_dir/iex/")
    g.add_argument("--from-counts", help="counts.json written by an earlier run")
    p.add_argument("--save-counts", help="also write the counts to this path")
    a = p.parse_args(argv)

    if a.dates:
        data = {f"{d[:4]}-{d[4:6]}-{d[6:]}": counts_for(d) for d in a.dates}
    else:
        data = json.loads(Path(a.from_counts).read_text())
    if a.save_counts:
        Path(a.save_counts).write_text(json.dumps(data))

    res = config.results_dir() / "iex_speed_bump_peak"
    res.mkdir(parents=True, exist_ok=True)
    (res / "counts.json").write_text(json.dumps(data))

    centers = np.arange(0, MAX_US, BIN_US) + BIN_US / 2
    plt.rcParams.update({"font.size": 10, "figure.dpi": 150})
    fig, ax = plt.subplots(figsize=(8, 3.8))
    rows = []
    for i, ((day, d), color) in enumerate(zip(data.items(), COLORS)):
        c = np.asarray(d["counts_5us_0_1000"], dtype=float)
        share = c / d["n"] * 100
        ax.plot(centers, share, color=color, linewidth=2, label=day)
        pk, excess, base = peak(c)
        rows.append((day, d["n"], pk, excess, base))
        y = share[int(pk // BIN_US)]
        delay = OUTBOUND_DELAY_US.get(day[:4])
        note = f"{day}: peak {pk:.0f}–{pk + BIN_US:.0f}µs" + (f"\n(outbound delay {delay}µs)" if delay is not None else "")
        ax.annotate(note, xy=(pk + BIN_US / 2, y), xytext=(pk + 70, y * [2.2, 0.8, 0.35, 3.5][i % 4]),
                    color=TEXT, fontsize=9, arrowprops={"arrowstyle": "-", "color": TEXT2, "linewidth": 0.8})
    ax.axvline(350, color=TEXT2, linewidth=1, linestyle="--")
    ax.set_yscale("log")
    ax.set_ylim(0.03, 10)
    ax.text(345, 6, "350µs inbound\nspeed bump", color=TEXT2, fontsize=9, va="top", ha="right")
    ax.set_xlim(200, 800)
    ax.set_title("How long an IEX best price lasts, SPY: share of price runs per 5µs", loc="left", color=TEXT,
                 fontsize=12, pad=10)
    ax.set_xlabel("lifetime of a best bid or ask (µs, DEEP event time)", color=TEXT2)
    ax.set_ylabel("% of best-price runs (log scale)", color=TEXT2)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}"))
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=TEXT2)
    ax.legend(frameon=False, loc="upper right", labelcolor=TEXT)
    fig.tight_layout()
    fig.savefig(res / "peak.png")
    plt.close(fig)

    md = ["# IEX best-price lifetimes: the speed-bump peak", "",
          "Best bid and ask lifetimes of IEX's own SPY quote, regular hours, DEEP message event time, 5µs bins. "
          "Generated by `scripts/speed_bump_peak.py` from `counts.json` (aggregates only).", "",
          "| Day | Best-price runs | Peak bin | Runs in the peak above baseline (380–650µs) | Share |",
          "|---|---|---|---|---|"]
    for day, n, pk, excess, base in rows:
        md.append(f"| {day} | {n:,} | {pk:.0f}–{pk + BIN_US:.0f}µs | {excess:,.0f} (baseline ~{base:,.0f} per bin) | {excess / n:.1%} |")
    if len(rows) >= 2 and rows[0][0].startswith("2022"):
        md += ["", f"The {rows[1][0]} peak sits {rows[0][2] - rows[1][2]:.0f}µs earlier than the {rows[0][0]} peak. "
               "That matches IEX's 37µs outbound delay, which went away in the 2024 data center migration (CLAUDE.md): "
               "a trader reacting to IEX's own quote now sees it ~37µs sooner, so the reaction lands ~37µs earlier. "
               "Our reading, not yet tested: the peak is such reactions (cancels or IOCs) passing the 350µs inbound "
               "delay, which would leave ~100µs for network and reaction time. Two days only."]
    md += ["", "![](peak.png)", ""]
    (res / "summary.md").write_text("\n".join(md))
    print("\n".join(md))


if __name__ == "__main__":
    main()
