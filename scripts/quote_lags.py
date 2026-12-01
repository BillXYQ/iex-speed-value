#!/usr/bin/env python3
"""Q1/Q2: IEX's response to NASDAQ moves that leave an IEX quote exposed, for one day.

  python3 scripts/quote_lags.py --date 20250303 [--min-move 1] [--window-us 5000]
      [--pre-window-us 1000] [--batch-window-ns 0]

Reads {parsed_data_dir}/{nasdaq,iex}/DATE/SPY_bbo.parquet. If the IEX DEEP+
SPY_orders.parquet (DEEP+) exists, responses are attributed to order events (D-Limit
reprice / cancel / execution ...) via src/research/order_fates.py. Writes
  {parsed_data_dir}/quote_lags/DATE/events.parquet                (gitignored)
  results/quote_lags_DATE_minN/summary.md, summary.json, fast_slow.csv, timing_by_group.csv,
  lag_histogram.png, stale_quote_survival.png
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
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config  # noqa: E402
from src.research.nbbo import build_nbbo  # noqa: E402
from src.research.order_fates import label_events  # noqa: E402
from src.research.quote_lags import (SPEED_BUMP_US, add_busy_columns, attribute, attribute_levels,  # noqa: E402
                                     fast_slow_table, quiet_mask,
                                     find_events,
                                     summarize, survival, timing_by_group)
from src.research.schema import (load_table, validate_bbo, validate_levels,  # noqa: E402
                                 validate_orders, validate_trades)

NY = ZoneInfo("America/New_York")
BLUE, TEXT, TEXT2, GRID = "#257de0", "#191919", "#666666", "#e5e5e5"


def _style(ax, title, xlabel, ylabel):
    ax.axvline(SPEED_BUMP_US, color=TEXT2, linewidth=1, linestyle="--")
    ax.axvline(0, color=GRID, linewidth=1)
    ax.set_title(title, loc="left", color=TEXT, fontsize=12, pad=10)
    ax.set_xlabel(xlabel, color=TEXT2)
    ax.set_ylabel(ylabel, color=TEXT2)
    ax.grid(True, axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=TEXT2)


def plot_hist(lags_us: np.ndarray, pre_us: float, window_us: float, path: Path, title: str) -> None:
    """Lag histogram on a symmetric log axis, so negative lags (IEX moved first) show."""
    fig, ax = plt.subplots(figsize=(7.5, 3.8), dpi=150)
    neg = -np.logspace(np.log10(max(pre_us, 11)), 1, 15)
    pos = np.logspace(1, np.log10(window_us), 45)
    bins = np.unique(np.r_[neg, np.linspace(-10, 10, 5), pos])
    ax.hist(lags_us, bins=bins, color=BLUE, edgecolor="white", linewidth=0.5)
    ax.set_xscale("symlog", linthresh=10)
    ax.text(SPEED_BUMP_US / 1.08, ax.get_ylim()[1] * 0.97, "350µs speed bump", color=TEXT2, fontsize=9,
            va="top", ha="right")
    sub = (f"responses: {len(lags_us):,}; before NASDAQ (lag < 0): {np.mean(lags_us < 0):.1%}; "
           f"same ns (lag = 0): {np.mean(lags_us == 0):.1%}")
    _style(ax, title, "lag from NASDAQ move to IEX leaving the stale price (µs, symmetric log)", "events")
    ax.text(0, 1.0, sub, transform=ax.transAxes, color=TEXT2, fontsize=8, va="bottom")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def plot_survival(km, pre_us: float, window_us: float, path: Path, title: str) -> None:
    """Kaplan-Meier: share of exposed IEX quotes still at the stale price t µs after t0."""
    fig, ax = plt.subplots(figsize=(7.5, 3.8), dpi=150)
    x = np.r_[-pre_us, km["time_us"].to_numpy(), window_us]
    y = np.r_[1.0, km["survival"].to_numpy(), km["survival"].to_numpy()[-1] if len(km) else 1.0]
    ax.step(x, y, where="post", color=BLUE, linewidth=2)
    ax.set_xscale("symlog", linthresh=10)
    ax.set_ylim(0, 1.02)
    _style(ax, title, "time since the NASDAQ move (µs, symmetric log)", "share still stale")
    ax.text(SPEED_BUMP_US * 1.08, 0.97, "350µs: earliest a\nzero-latency taker arrives", color=TEXT2,
            fontsize=8, va="top")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


GROUP_COLORS = ["#257de0", "#f47230", "#00b894"]  # categorical slots 1-3 (validated all-pairs)


def plot_by_group(ev: pd.DataFrame, path: Path, title: str, lo: int = -600, hi: int = 1500, step: int = 10) -> None:
    """Lag distribution per responder group on a linear axis: share of each group's
    responses per 10µs bin, so groups of different size compare by shape."""
    r = ev[(ev["outcome"] == "responded") & ev["resp_group"].notna()]
    groups = r["resp_group"].value_counts()
    groups = [g for g in groups.index if not str(g).startswith("unclear")][:3]
    bins = np.arange(lo, hi + step, step)
    fig, ax = plt.subplots(figsize=(8, 3.8), dpi=150)
    for g, color in zip(groups, GROUP_COLORS):
        x = r.loc[r["resp_group"] == g, "lag_us"].to_numpy(dtype=float)
        h, _ = np.histogram(x, bins=bins)
        share = h / len(x) * 100
        ax.plot(bins[:-1] + step / 2, share, color=color, linewidth=2, label=f"{g} (n={len(x):,})")
        k = int(share.argmax())
        if share[k] >= 5:  # label only a clear peak
            ax.annotate(f"peak {bins[k]:.0f}–{bins[k] + step:.0f}µs", xy=(bins[k] + step / 2, share[k]),
                        xytext=(bins[k] - 30, share[k]), color=TEXT, fontsize=8, va="center", ha="right")
    _style(ax, title, "lag from NASDAQ move to IEX leaving the stale price (µs)", f"% of the group per {step}µs")
    ax.set_xlim(lo, hi)
    ax.set_ylim(0, None)
    ax.text(SPEED_BUMP_US + 15, ax.get_ylim()[1] * 0.55, "350µs\nspeed bump", color=TEXT2, fontsize=9, va="top")
    ax.legend(frameon=False, loc="upper right", fontsize=8, labelcolor=TEXT)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--date", required=True, help="YYYYMMDD")
    p.add_argument("--min-move", type=int, default=1, help="minimum NASDAQ move in ticks (cents)")
    p.add_argument("--window-us", type=float, default=5_000)
    p.add_argument("--pre-window-us", type=float, default=1_000,
                   help="look this far before the NASDAQ move for IEX's quote (catches predictive reprices)")
    p.add_argument("--batch-window-ns", type=int, default=0, help="D-Limit batch grouping window")
    p.add_argument("--quiet-us", type=float, default=1_000,
                   help="'quiet' events: no top-of-book update on either venue this long before the move")
    p.add_argument("--quiet-grid", default="250,500,1000,2000", help="windows for the busy/quiet sensitivity table")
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

    lo = pd.Timestamp.combine(d, dt.time(9, 30)).tz_localize(NY).value
    hi = pd.Timestamp.combine(d, dt.time(16, 0)).tz_localize(NY).value
    ev = find_events(books["nasdaq"], books["iex"], min_move_ticks=a.min_move, window_us=a.window_us,
                     pre_window_us=a.pre_window_us, start_ns=lo, end_ns=hi)

    day_dir = parsed / "iex" / a.date
    orders_path = day_dir / "SPY_orders.parquet"
    levels_path, trades_path = day_dir / "SPY_levels.parquet", day_dir / "SPY_trades.parquet"
    attributed = orders_path.exists()
    method = "DEEP+ order events" if attributed else None
    if not attributed and levels_path.exists() and trades_path.exists():
        # DEEP: no order IDs, classify by how the stale price level changed
        levels, trades = load_table(levels_path, "levels"), load_table(trades_path, "trades")
        r1, r2 = validate_levels(levels), validate_trades(trades)
        print(f"iex levels: {len(levels):,} rows  validation: {r1}\niex trades: {len(trades):,} rows  validation: {r2}")
        if r1.ok and r2.ok:
            ev = attribute_levels(ev, levels, trades)
            attributed, method = True, "DEEP price levels (no order IDs)"
    elif attributed:
        orders = load_table(orders_path, "orders")
        rep = validate_orders(orders)
        print(f"iex orders: {len(orders):,} rows  validation: {rep}")
        if rep.ok:
            lab = label_events(orders, build_nbbo([books["iex"], books["nasdaq"]]),
                               batch_window_ns=a.batch_window_ns)
            ev = attribute(ev, lab)
        else:
            attributed = False

    ev = add_busy_columns(ev, books["nasdaq"], books["iex"])
    out_dir = parsed / "quote_lags" / a.date
    out_dir.mkdir(parents=True, exist_ok=True)
    ev.to_parquet(out_dir / f"events_min{a.min_move}.parquet", index=False)

    res = config.results_dir() / f"quote_lags_{a.date}_min{a.min_move}"
    res.mkdir(parents=True, exist_ok=True)
    quiet_name = f"quiet ({a.quiet_us:g} µs before)"
    subsets = {"all events": ev, "first exposure only": ev[ev["first_exposure"]],
               "crossed (takeable)": ev[ev["crossed"]], quiet_name: ev[quiet_mask(ev, a.quiet_us)]}
    sums = {k: summarize(v) for k, v in subsets.items()}
    (res / "summary.json").write_text(json.dumps(sums, indent=2))
    lags = ev.loc[ev["outcome"] == "responded", "lag_us"].to_numpy()
    if len(lags):
        plot_hist(lags, a.pre_window_us, a.window_us, res / "lag_histogram.png",
                  f"IEX SPY {d}: response to NASDAQ moves ≥ {a.min_move}¢")
        plot_survival(survival(ev), a.pre_window_us, a.window_us, res / "stale_quote_survival.png",
                      f"IEX SPY {d}: exposed quotes still stale after a NASDAQ move")
    fs, tg = fast_slow_table(ev), timing_by_group(ev)
    if not fs.empty:
        fs.to_csv(res / "fast_slow.csv")
        tg.to_csv(res / "timing_by_group.csv")
        plot_by_group(ev, res / "lag_by_group.png", f"IEX SPY {d}: when each kind of response happens")
        q = ev[quiet_mask(ev, a.quiet_us)]
        if (q["outcome"] == "responded").sum() >= 100:
            plot_by_group(q, res / "lag_by_group_quiet.png",
                          f"IEX SPY {d}, quiet events only (nothing moved {a.quiet_us:g} µs before)")
    busy_rows = []
    for w in [float(x) for x in a.quiet_grid.split(",")]:
        q = ev[quiet_mask(ev, w)]
        sm = summarize(q) if len(q) else {}
        row = {"window_us": w, "events": len(q), "share_of_all": len(q) / max(len(ev), 1),
               "crossed": int(q["crossed"].sum()) if len(q) else 0,
               "km_lag_us_p50": sm.get("km_lag_us_p50", np.nan),
               "early_share": sm.get("early_share_of_responses", np.nan),
               "fast_share": sm.get("fast_share_of_responses", np.nan)}
        if "resp_group" in q:
            r = q[q["outcome"] == "responded"]["resp_group"].value_counts(normalize=True)
            for g, v in r.items():
                row[f"share {g}"] = v
        busy_rows.append(row)
    busy = pd.DataFrame(busy_rows)
    busy.to_csv(res / "quiet_sensitivity.csv", index=False)

    def fmt(x):
        return f"{x:,.1f}" if isinstance(x, float) else f"{x:,}"
    lines = [f"# IEX response to NASDAQ moves, SPY {d}", "",
             f"Events: NASDAQ best bid falls (ask rises) by ≥ {a.min_move}¢ and leaves IEX's best bid (ask) "
             f"above (below) it. IEX's quote is read {a.pre_window_us:g} µs before the move, so lags can be "
             f"negative; window {a.window_us:g} µs; 09:30–16:00 New York time. Lags use each exchange's own "
             "timestamps; see src/research/quote_lags.py. km_* = Kaplan-Meier (slow events not dropped); "
             "cond_* = among responses only (biased fast).", "",
             "| | " + " | ".join(subsets) + " |", "|---|" + "---|" * len(subsets)]
    for k in sums["all events"]:
        lines.append(f"| {k} | " + " | ".join(fmt(sums[n].get(k, 0)) for n in subsets) + " |")
    if not fs.empty:
        lines += ["", "## Who moved the exposed quote (share of responses in each speed bucket)", "",
                  fs.to_markdown(floatfmt=".3f"),
                  "", "## Timing by responder (placebo: do plain cancels also come in under 350µs?)", "",
                  tg.to_markdown(floatfmt=".2f"),
                  "", "A fast share is an upper bound on IEX-initiated repricing: a customer reacting to an "
                  "earlier signal elsewhere (ES, Arca, Cboe) can also arrive inside 350µs of this NASDAQ move."]
    lines += ["", "## Busy vs. quiet: drop events where either venue's top of book moved just before",
              "", "Quiet at W = no best bid/offer update (price or size) on NASDAQ or IEX in the W µs before "
              "the NASDAQ move (`add_busy_columns`).", "", busy.to_markdown(index=False, floatfmt=".3f")]
    if attributed:
        lines += ["", f"Attribution method: {method}."]
    else:
        lines += ["", "No DEEP+ orders or DEEP levels/trades tables for this day, so responses are not attributed."]
    figs = [f for f in ("lag_histogram.png", "stale_quote_survival.png", "lag_by_group.png",
                        "lag_by_group_quiet.png") if (res / f).exists()]
    if figs:
        lines += ["", "## Figures", ""] + [f"![]({f})" for f in figs]
    (res / "summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"Wrote {res}")


if __name__ == "__main__":
    main()
