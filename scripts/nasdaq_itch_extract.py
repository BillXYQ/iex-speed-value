#!/usr/bin/env python3
"""Build the NASDAQ SPY order book for one day from the 10-minute ITCH .pcap.zst files.

  python3 scripts/nasdaq_itch_extract.py --date 20250212            # run again until "done"

LICENSED DATA: run this only on the machine that holds the raw NASDAQ files. Output
goes to {parsed_data_dir}/nasdaq/YYYYMMDD/ (SPY_bbo.parquet, SPY_trades.parquet and a
per-file cache in _events/), which must stay local and out of git (CLAUDE.md).

The scan is resumable: each 10-minute file's SPY messages are cached as soon as they
are found, so a run cut short (e.g. by a time limit) continues where it stopped.
Files from the previous evening (the first files of a UTC day) are skipped: only files
whose New York date is the trade date are used. Needs `pip install zstandard`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config  # noqa: E402
from src.research.nasdaq_itch import BookStats, ScanStats, build_book, find_locate, scan  # noqa: E402
from src.research.schema import validate_bbo, validate_trades  # noqa: E402

NY = "America/New_York"
NAME = re.compile(r"(\d{8}T\d{6})\.pcap\.zst$")
REPO = Path(__file__).resolve().parent.parent
CACHE_VERSION = 2  # bump when the scan changes: old caches are ignored (files can't always be deleted)


def day_files(date_str: str) -> list[Path]:
    d = pd.Timestamp(date_str).date()
    out = []
    for p in sorted(config.xnas_day_dir(date_str).glob("*.pcap.zst")):
        m = NAME.search(p.name)
        if m and pd.Timestamp(m.group(1), tz="UTC").tz_convert(NY).date() == d:
            out.append(p)
    return out


def _reader(path: Path):
    import zstandard
    fh = open(path, "rb")
    return fh, zstandard.ZstdDecompressor().stream_reader(fh)


def _scan_one(args) -> tuple[str, dict]:
    path, locate, symbol, cache = args
    fh, r = _reader(Path(path))
    st = ScanStats()
    try:
        ev = scan(r.read, locate, symbol, stats=st)
    finally:
        r.close()
        fh.close()
    tmp = Path(cache).with_suffix(".tmp.npz")
    np.savez(tmp, **ev)
    tmp.rename(cache)
    return Path(path).name, {"hits": st.hits, "kept": dict(st.kept), "rejected": st.rejected}


def check_out_dir(out_dir: Path) -> None:
    raw = config.raw_data_dir().resolve()
    o = out_dir.resolve()
    if o == raw or raw in o.parents:
        sys.exit("refusing to write inside the read-only raw data folder")
    if REPO.resolve() in o.parents and not str(o.relative_to(REPO.resolve())).startswith("data/parsed"):
        sys.exit("NASDAQ output inside the repo must go under data/parsed/ (gitignored)")
    if "sample" in o.parts:
        sys.exit("NASDAQ data must never go into data/sample/")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--date", required=True)
    p.add_argument("--symbol", default="SPY")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--max-seconds", type=float, default=150, help="stop scanning new files after this")
    a = p.parse_args(argv)
    t0 = time.time()

    out_dir = config.parsed_data_dir() / "nasdaq" / a.date
    check_out_dir(out_dir)
    cache_dir = out_dir / f"_events_v{CACHE_VERSION}"
    cache_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / f"manifest_v{CACHE_VERSION}.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {"files": {}}

    files = day_files(a.date)
    if not files:
        sys.exit(f"no NASDAQ files for {a.date} in {config.xnas_day_dir(a.date)}")
    if "locate" not in manifest:
        for f in files[:6]:
            fh, r = _reader(f)
            loc = find_locate(r.read(400 << 20), a.symbol)
            r.close(); fh.close()
            if loc is not None:
                manifest["locate"] = loc
                break
        else:
            sys.exit("stock directory message for the symbol not found in the first files")
    locate = manifest["locate"]
    print(f"{len(files)} files for {a.date}; {a.symbol} stock locate {locate}", flush=True)

    todo = [f for f in files if not (cache_dir / (f.name + ".npz")).exists()]
    # biggest files first so the time limit is used well
    todo.sort(key=lambda f: -f.stat().st_size)
    if todo:
        jobs = [(str(f), locate, a.symbol, str(cache_dir / (f.name + ".npz"))) for f in todo]
        with Pool(a.workers) as pool:
            it = pool.imap_unordered(_scan_one, jobs)
            done = 0
            for name, st in it:
                manifest["files"][name] = st
                done += 1
                print(f"  {name}: {sum(st['kept'].values()):,} messages ({time.time() - t0:.0f}s)", flush=True)
                manifest_path.write_text(json.dumps(manifest, indent=1))
                if time.time() - t0 > a.max_seconds and done < len(jobs):
                    pool.terminate()
                    break
        left = [f for f in files if not (cache_dir / (f.name + ".npz")).exists()]
        print(f"scanned {done} files in {time.time() - t0:.0f}s; {len(left)} left")
        if left:
            print("not done: run the same command again to continue")
            return

    def loader(path):
        def load():
            with np.load(path) as z:
                return {k: z[k] for k in z.files}
        return load

    parts = [loader(cache_dir / (f.name + ".npz")) for f in files]  # read one file at a time
    midnight = pd.Timestamp(a.date, tz=NY).value
    bs = BookStats()
    bbo, trades = build_book(parts, midnight, a.symbol, stats=bs)
    r1, r2 = validate_bbo(bbo), validate_trades(trades)
    print(f"book: {bs}")
    print(f"bbo: {len(bbo):,} rows  validation: {r1}\ntrades: {len(trades):,} rows  validation: {r2}")
    if not (r1.ok and r2.ok):
        sys.exit("validation failed; nothing written")
    bbo.to_parquet(out_dir / f"{a.symbol}_bbo.parquet", index=False)
    trades.to_parquet(out_dir / f"{a.symbol}_trades.parquet", index=False)
    manifest["book"] = {k: (dict(v) if hasattr(v, "items") else v) for k, v in vars(bs).items()}
    manifest_path.write_text(json.dumps(manifest, indent=1))
    print(f"done: wrote {out_dir} ({time.time() - t0:.0f}s). Licensed data: keep it local.")


if __name__ == "__main__":
    main()
