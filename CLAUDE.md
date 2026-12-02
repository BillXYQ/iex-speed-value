# CLAUDE.md

FIN 556 (UIUC Algorithmic Market Microstructure) group project: the value of speed on IEX, via NASDAQ → IEX cross-venue quote propagation in SPY, plus a stale-quote taking strategy whose simulated latency is swept to find where it stops paying.

- Full plan, roles and ordered timeline: `docs/PROJECT_PLAN.md`.
- Scope: SPY only, ~5 trading days. Out of scope: FPGA/hardware, market making, other symbols, SPY → leveraged ETF lead-lag. D-Limit before/after is a stretch goal.
- Each teammate keeps their own repo. This repo holds research and evaluation (`src/research/`, Yiqi). Parsers live in Aditi's repo (https://github.com/AditiB12/Cross-Venue-Quote-Propagation-and-the-Value-of-Speed-on-IEX), Strategy Studio code in Qunbo's repo (link TBD).
- The interface with Aditi is her `docs/data_format.md` (mirrored in `docs/data_format.md` here; hers wins). Read her Parquet only through `src/research/schema.load_table`.

## Authorship
- In docs and attributions, write my name as **Yiqi (Yiqi Xu)**.

## Git workflow
- Never push directly to `main` (the initial commit was the only exception).
- Every feature gets its own branch and goes through a pull request.
- Commit messages are in English.

## Data and paths
- Raw data lives on OneDrive, outside the repo:
  `/Users/bill/Library/CloudStorage/OneDrive-UniversityofIllinois-Urbana/Course Files/FIN556`
- That folder is **read-only for code**: never modify, move, or delete anything in it. New raw files are only added there by hand (downloads).
- Raw data layout (source: the professor's archive https://vpn2.fintech.illinois.edu/pcaps/, campus VPN + Illinois login):
  - IEX DEEP: `iexdownloaderparser/data/iex_downloads/DEEP/data_feeds_YYYYMMDD_YYYYMMDD_IEXTP1_DEEP1.0.pcap.gz`. Only DEEP (price levels) exists for Feb–Apr 2025, no DEEP+.
  - NASDAQ TotalView-ITCH: `data/xnas/YYYYMMDD/ny4-xnas-tvitch-a-YYYYMMDDTHHMMSS.pcap.zst` (10-minute files, UTC in the name), with a `YYYYMMDD_server_sizes.txt` (next to or inside the day folder) listing the server's file sizes for checking downloads. How to download a day: `docs/data_download.md`.
- **NASDAQ (and CME) data is licensed: never anywhere public.** The professor allows sharing it inside the team (Discord, OneDrive, private GitHub repos, the course VM), but not in a public place. This repo is public, so no raw files, parsed NASDAQ tables or NASDAQ rows (including in `data/sample/`) may be committed here, and the final submission carries only aggregates. Aggregate results (statistics, figures) are fine. IEX data has no such restriction.
- Parsed tables (IEX and NASDAQ) live in a local clone's gitignored `data/parsed/`; on Bill's Mac that is `~/Documents/iex-speed-value/data/parsed/`. NASDAQ-derived rows may go to teammates through those internal channels but never into this repo; only aggregate results go into `results/`.
- Code gets paths only from `src/config.py` (backed by `config/config.example.yaml`, the gitignored `config/config.local.yaml`, or the `IEX_SPEED_RAW_DATA` env var). Don't hard-code the path anywhere else.
- Never commit `*.pcap`, `*.pcap.gz`, `*.pcap.zst`, `*.pcapng`, `data/raw/`, or any file > 50MB. Only small IEX samples go in `data/sample/`.

## IEX latency: set it by the data date
| Period | Inbound (orders) | Outbound (incl. market data) |
|---|---|---|
| Before Feb 2021 | 350µs | 350µs |
| Feb 2021 – 2024 data center migration | 350µs | 37µs |
| During 2024 migration (a few weeks) | ~387µs; routable orders get an extra 350µs | 37µs |
| After 2024 migration | 350µs | negligible (ignore) |

- Inbound delay is always 350µs, apart from the 2024 migration weeks noted above. Dates, sources and the bumps these changes explain: `docs/latency_timeline.md`.
- IEX's own inbound market data from other venues is not delayed.
- **D-Limit** launched **2020-10-01**. The clean before/after comparison is **2020 Q3 (Jul–Sep)** vs. **Oct 2020 – Jan 2021** (ends before the Feb 2021 outbound change).
