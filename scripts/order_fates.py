#!/usr/bin/env python3
"""Label IEX DEEP+ order events and summarize order fates for one day.

  python3 scripts/order_fates.py --date 20250303 [--with-nasdaq] [--no-batch] [--no-nbbo]

Reads Aditi's Parquet from {parsed_data_dir}/iex/DATE/SPY_orders.parquet (and the
IEX / NASDAQ SPY_bbo.parquet for the IEX+NASDAQ best bid/offer). Writes
  {parsed_data_dir}/iex/DATE/SPY_order_lives.parquet       (gitignored)
  results/order_fates_DATE[_variant]/summary.md, label_counts.csv, fate_summary.csv
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config  # noqa: E402
from src.research.nbbo import build_nbbo  # noqa: E402
from src.research.order_fates import fate_summary, label_counts, label_events, order_lives  # noqa: E402
from src.research.schema import load_table, validate_orders  # noqa: E402

NY = ZoneInfo("America/New_York")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--date", required=True, help="YYYYMMDD")
    p.add_argument("--with-nasdaq", action="store_true", help="include NASDAQ in the best bid/offer")
    p.add_argument("--no-batch", action="store_true", help="sensitivity: drop the same-timestamp batch test")
    p.add_argument("--no-nbbo", action="store_true", help="sensitivity: drop the one-tick-beyond-NBBO test")
    p.add_argument("--optin-ms", type=float, default=10.0)
    p.add_argument("--tol-ms", type=float, default=1.0)
    p.add_argument("--batch-window-ns", type=int, default=0,
                   help="group same-side D-Limit-like moves within this many ns into one batch")
    a = p.parse_args(argv)

    parsed = config.parsed_data_dir()
    day = parsed / "iex" / a.date
    orders = load_table(day / "SPY_orders.parquet", "orders")
    rep = validate_orders(orders)
    print(f"orders: {len(orders):,} rows  validation: {rep}")
    if not rep.ok:
        sys.exit("orders failed validation; stopping")

    bbos = [load_table(day / "SPY_bbo.parquet", "bbo")]
    if a.with_nasdaq:
        bbos.append(load_table(parsed / "nasdaq" / a.date / "SPY_bbo.parquet", "bbo"))
    nbbo = build_nbbo(bbos)

    lab = label_events(orders, nbbo, use_batch=not a.no_batch, use_nbbo=not a.no_nbbo,
                       optin_ms=a.optin_ms, tol_ms=a.tol_ms, batch_window_ns=a.batch_window_ns)
    d = dt.datetime.strptime(a.date, "%Y%m%d").date()
    close_ns = pd.Timestamp.combine(d, dt.time(16, 0)).tz_localize(NY).value
    lives = order_lives(lab, session_end_ns=close_ns)
    lives.to_parquet(day / "SPY_order_lives.parquet", index=False)

    variant = "".join(s for s, on in (("_nasdaq", a.with_nasdaq), ("_nobatch", a.no_batch),
                                      ("_nonbbo", a.no_nbbo)) if on)
    res = config.results_dir() / f"order_fates_{a.date}{variant}"
    res.mkdir(parents=True, exist_ok=True)
    counts, fates = label_counts(lab), fate_summary(lives)
    counts.to_csv(res / "label_counts.csv", header=["events"])
    fates.to_csv(res / "fate_summary.csv")
    best = "IEX + NASDAQ" if a.with_nasdaq else "IEX only"
    (res / "summary.md").write_text(
        f"# Order fates, IEX SPY {d}\n\n"
        f"Best bid/offer used for the one-tick test: {best}. Batch test: {not a.no_batch}. "
        f"NBBO test (low-confidence `dlimit_adjust_single`): {not a.no_nbbo}. Batch window: "
        f"{a.batch_window_ns} ns. Opt-in window: {a.optin_ms} ± {a.tol_ms} ms.\n\n"
        f"## Event labels\n\n{counts.to_frame('events').to_markdown()}\n\n"
        f"## Order lives by end reason\n\n{fates.to_markdown()}\n")
    print(f"Wrote {res}")


if __name__ == "__main__":
    main()
