#!/usr/bin/env python3
"""Extract one symbol from a full-day IEX DEEP pcap(ng).gz into Parquet tables.

  python3 scripts/iex_deep_extract.py --date 20250212
  python3 scripts/iex_deep_extract.py --pcap /path/to/file.pcap.gz --date 20220801 \
      --compare-tick-file /path/to/tick_SPY_20220801.txt.gz

Reads the raw file from raw_data_dir (src/config.py) unless --pcap is given; never
writes there. Writes {parsed_data_dir}/iex/YYYYMMDD/SPY_levels.parquet,
SPY_trades.parquet and SPY_bbo.parquet (gitignored). Timestamps in all three are the
DEEP message event times (unlike the course parser's tick file, which keeps only
the packet send time). Uses rapidgzip (pip install rapidgzip) for parallel
decompression when available; plain gzip works but is several times slower.

Files above --resumable-above (default 7 GB compressed) are done in steps that each
fit --max-seconds (seek index, then 8 GB segments of the decompressed stream, then the
tables); run the same command again until it says "Wrote". The step state lives in
--cache-dir (default ~/.cache/iex-speed-value/iex/YYYYMMDD).

Stop-gap for the research side until Aditi's DEEP decoder exists; see
src/research/iex_deep.py for how it finds and checks the messages.
"""

from __future__ import annotations

import argparse
import gzip
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config  # noqa: E402
from src.research.course_parser_io import build_bbo, read_tick_file  # noqa: E402
from src.research.iex_deep import (ExtractStats, extract_symbol, extract_symbol_resumable,  # noqa: E402
                                   levels_to_course_like)
from src.research.schema import validate_bbo, validate_levels, validate_trades  # noqa: E402


def open_gz(path: Path, threads: int):
    try:
        import rapidgzip
        return rapidgzip.open(str(path), parallelization=threads)
    except ImportError:
        print("rapidgzip not installed, falling back to gzip (slow)")
        return gzip.open(path, "rb")


def compare_with_tick_file(levels, trades, tick_path: Path) -> dict:
    """Same updates in the same order as the course parser? Send time = its timestamp?"""
    c_lv, c_tr = read_tick_file(tick_path)
    out = {"course_levels": len(c_lv), "our_levels": len(levels),
           "course_trades": len(c_tr), "our_trades": int((trades["message_type"] == "T").sum())}
    if len(c_lv) == len(levels):
        same = ((c_lv["side"].to_numpy() == levels["side"].to_numpy())
                & (c_lv["price"].to_numpy("int64") == levels["price"].to_numpy("int64"))
                & (c_lv["size"].to_numpy("int64") == levels["size"].to_numpy("int64")))
        out["levels_same_side_price_size"] = float(same.mean())
        out["partial_flag_agrees"] = float((c_lv["is_partial"].to_numpy()
                                            == ((levels["flags"].to_numpy("int64") & 1) == 0)).mean())
        send = levels["ts_send_ns"].to_numpy("int64", na_value=-1)
        out["course_ts_equals_send_time"] = float((c_lv["ts_exch_ns"].to_numpy("int64") == send).mean())
        lag = send - levels["ts_exch_ns"].to_numpy("int64")
        out["send_minus_event_us_p50_p99"] = [float(np.percentile(lag, q)) / 1e3 for q in (50, 99)]
    return out


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--date", required=True, help="trade date YYYYMMDD")
    p.add_argument("--pcap", help="DEEP pcap(ng).gz path (default: config.iex_deep_file(date))")
    p.add_argument("--symbol", default="SPY")
    p.add_argument("--out-dir", help="default: {parsed_data_dir}/iex/YYYYMMDD")
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--compare-tick-file", help="course parser tick file to cross-check against (optional)")
    p.add_argument("--max-seconds", type=float, default=140, help="time budget per run in resumable mode")
    p.add_argument("--resumable-above", type=float, default=7e9, help="compressed bytes above which to use steps")
    p.add_argument("--cache-dir", help="step state for resumable mode")
    a = p.parse_args(argv)

    pcap = Path(a.pcap) if a.pcap else config.iex_deep_file(a.date)
    out_dir = Path(a.out_dir) if a.out_dir else config.parsed_data_dir() / "iex" / a.date
    raw = config.raw_data_dir().resolve()
    if raw == out_dir.resolve() or raw in out_dir.resolve().parents:
        sys.exit("refusing to write inside the read-only raw data folder")

    expected = config.server_sizes(a.date).get(pcap.name)
    if expected is not None and pcap.stat().st_size != expected:
        sys.exit(f"{pcap.name} is {pcap.stat().st_size:,} bytes but the server has {expected:,}: download not complete")
    t0 = time.time()
    if pcap.stat().st_size > a.resumable_above:
        cache = Path(a.cache_dir) if a.cache_dir else Path.home() / ".cache" / "iex-speed-value" / "iex" / a.date
        print(f"{pcap.name}: {pcap.stat().st_size / 1e9:.1f} GB, resumable mode (state in {cache})", flush=True)
        out = extract_symbol_resumable(pcap, a.symbol, cache, max_seconds=a.max_seconds, threads=a.threads,
                                       log=lambda *m: print(*m, flush=True))
        if out is None:
            print("not done: run the same command again to continue")
            return
        levels, trades, st = out
    else:
        st = ExtractStats()
        with open_gz(pcap, a.threads) as f:
            levels, trades = extract_symbol(f.read, a.symbol, stats=st)
    print(f"{pcap.name}: {time.time() - t0:.0f}s  {st}")

    r1, r2 = validate_levels(levels), validate_trades(trades)
    print(f"levels: {len(levels):,} rows  validation: {r1}\ntrades: {len(trades):,} rows  validation: {r2}")
    bbo = build_bbo(levels_to_course_like(levels), venue="IEX", symbol=a.symbol)
    r3 = validate_bbo(bbo)
    print(f"bbo: {len(bbo):,} rows  validation: {r3}")
    if not (r1.ok and r2.ok and r3.ok):
        sys.exit("validation failed; nothing written")

    out_dir.mkdir(parents=True, exist_ok=True)
    for name, df in (("levels", levels), ("trades", trades), ("bbo", bbo)):
        df.to_parquet(out_dir / f"{a.symbol}_{name}.parquet", index=False)
    print(f"Wrote {out_dir}  ({time.time() - t0:.0f}s total)")

    if a.compare_tick_file:
        print("Cross-check vs course tick file:", compare_with_tick_file(levels, trades, Path(a.compare_tick_file)))


if __name__ == "__main__":
    main()
