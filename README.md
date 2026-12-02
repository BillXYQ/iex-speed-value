# What Is Speed Worth on IEX?

**FIN 556 — Algorithmic Market Microstructure (UIUC), group project.**
This repository: research and evaluation by Yiqi (Yiqi Xu).

IEX delays every incoming order by 350 µs (the "speed bump"), while its own view of other venues' prices is not delayed. We ask how much speed is still worth there, using SPY:

1. **Q1.** After NASDAQ's best bid or offer moves, how fast does IEX's quote follow?
2. **Q2.** How much of that is IEX repricing D-Limit orders vs. customers cancelling?
3. **Q3.** Do stale IEX quotes end by being cancelled or by being traded against ("sniped")?
4. **Q4.** A strategy that takes stale IEX quotes and hedges on NASDAQ: at what reaction latency does it stop paying after fees?

**How the team works:** each member runs 3 trading days end to end (raw data → results) with the same strategy and the same Python backtester ([`docs/strategy_spec.md`](docs/strategy_spec.md)); the final report combines all 9 days. This repo holds Yiqi's days (2025-02-12, 2025-04-07, 2025-04-09) and the shared research and backtest code.

## Main findings so far (Yiqi's 3 days)

Full table: [`results/day_comparison.md`](results/day_comparison.md). Every change and its result: [`docs/iteration_log.md`](docs/iteration_log.md).

| | 2025-02-12 (calm) | 2025-04-07 (volatile) | 2025-04-09 (volatile) |
|---|---|---|---|
| IEX's own SPY spread, median | 5¢ | 81¢ | 58¢ |
| NASDAQ moves that leave an IEX quote stale | 33,163 | 102,117 | 46,088 |
| of which takeable (IEX crossed with NASDAQ) | 15 | 1,334 | 207 |
| Q1: median time for IEX to leave the stale price (all / quiet events) | 184 / 528 µs | 181 / 392 µs | 285 / 831 µs |
| Q3: responses where the stale quote was sniped | 6% | 13% | 14% |
| Q4: net $ after fees, N = 3¢, at L = 0 / 2 ms / 10 ms | 0.21 / 0 / 0 | 282 / 246 / 139 | 54 / 73 / −4 |
| Q4: fill rate at L = 0 / 2 ms / 10 ms | 2 signals only | 0.85 / 0.51 / 0.22 | 0.83 / 0.38 / 0.13 |

- **Opportunity scales with volatility.** The calm day has almost nothing to take; the tariff-week days have 14–89× more takeable events.
- **It lives in busy bursts.** Only 4–6% of the strategy's net PnL comes from signals with no quote change on either venue in the millisecond before.
- **Speed buys fills, not profitability.** The fill rate falls steadily with latency, but the trades that remain earn more per share, so PnL on 4/7 only halves at about 5 ms.
- **The speed bump leaves a fingerprint.** IEX best prices end in a sharp spike at 450–460 µs in 2025, 35 µs earlier than in 2022, matching the 37 µs outbound delay IEX removed in 2024 ([`docs/latency_timeline.md`](docs/latency_timeline.md)). Trades against freshly improved IEX quotes jump just after the bump, at 460–480 µs.
- **D-Limit-like repricing** ("moved one tick back", an upper bound) is 39–51% of IEX's responses, with a tight spike at 170–180 µs on quiet events.
- **After the 4/9 tariff-pause post (13:18 ET)**, takeable events per hour rose 6×, and for ~30 minutes IEX's displayed SPY book nearly emptied ([`results/split_20250409/`](results/split_20250409/)).

![Snipe-time histograms per day](results/iex_snipe_times/snipe_bars_log.png)

![Net PnL vs. latency, 2025-04-07](results/py_sweep_20250407/pnl_vs_latency.png)

**Limits:** IEX DEEP has price levels, not orders (no DEEP+ for 2025), so Q2 is an upper bound and new orders can't be told from modifies. The backtest is top of book, with no market impact and NASDAQ hedges filled in full. Lags compare two exchanges' clocks. Three days so far.

## Data

Raw data is **not** in this repository.

| Source | What | Where |
|---|---|---|
| IEX DEEP (price levels) | `data_feeds_YYYYMMDD_YYYYMMDD_IEXTP1_DEEP1.0.pcap.gz`, Feb–Apr 2025 | Professor's archive (campus VPN) |
| NASDAQ TotalView-ITCH 5.0 | 10-minute `.pcap.zst` files per day | Professor's archive or the course Box folder |

How to download a day and check it: [`docs/data_download.md`](docs/data_download.md).

**NASDAQ data is licensed:** fine to share inside the team, never public. This repo is public, so it holds only aggregate results (tables and figures), never NASDAQ rows.

## Setup

```bash
git clone https://github.com/BillXYQ/iex-speed-value.git
cd iex-speed-value
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp config/config.example.yaml config/config.local.yaml   # set raw_data_dir (and parsed/results dirs)
# or: export IEX_SPEED_RAW_DATA="/path/to/FIN556"

git config core.hooksPath .githooks                      # blocks commits of files > 50MB
```

All code reads paths through `src/config.py`.

## How to run one day

Each command resumes where it stopped (large files are processed in pieces); run it again until it prints done.

```bash
python3 scripts/iex_deep_extract.py --date YYYYMMDD      # IEX DEEP → SPY levels, trades, best bid/offer
python3 scripts/nasdaq_itch_extract.py --date YYYYMMDD   # NASDAQ ITCH → SPY order book → best bid/offer, trades
python3 scripts/py_latency_sweep.py --date YYYYMMDD      # Q4 backtest over N = 1–4¢, L = 0–10 ms
```

Research analyses (optional for teammates):

```bash
python3 scripts/quote_lags.py --date YYYYMMDD            # Q1–Q3: IEX response to NASDAQ moves, busy vs. quiet
python3 scripts/iex_bbo_prototype.py --from-parsed YYYYMMDD   # IEX spread and quote statistics
python3 scripts/snipe_times.py --dates D1 D2 ...         # time from an improved IEX quote to the first trade against it
python3 scripts/speed_bump_peak.py --dates D1 D2 ...     # best-price lifetimes and the speed-bump peak
python3 scripts/split_day.py --date YYYYMMDD --at HH:MM  # one day before vs. after a news time
python3 scripts/compare_days.py                          # results/day_comparison.md from all results/ folders
python3 -m pytest tests
```

To add a teammate's day to the comparison, drop their `results/py_sweep_YYYYMMDD/` folder into `results/` and run `compare_days.py`.

## Repository layout

```
src/config.py     data paths (the only place they are set)
src/research/     extractors (IEX DEEP, NASDAQ ITCH), book building, lags, snipe times, backtest, fees, cliffs
scripts/          one command per step (see above)
results/          aggregate tables and figures only
docs/             strategy spec, plan, data format, fees, latency timeline, iteration log, report outline
config/           paths (config.local.yaml is gitignored) and exchange fees (fees.yaml)
tests/            unit tests (58)
```

## Team

| Member | Repo |
|---|---|
| Qunbo Zhou (lead) | link TBD |
| Aditi Bhatt | [Cross-Venue-Quote-Propagation-and-the-Value-of-Speed-on-IEX](https://github.com/AditiB12/Cross-Venue-Quote-Propagation-and-the-Value-of-Speed-on-IEX) |
| Yiqi (Yiqi Xu) | this repo |

Workflow here: one branch per change, merged through a pull request.

## References

- IEX speed bump: https://www.iex.io/technology
- IEX, Updating the IEX Exchange Architecture for 2021: https://iex.io/article/updating-the-iex-exchange-architecture-for-2021
- SEC Release 34-101018 (IEX 2024 data center migration): https://sec.gov/files/rules/sro/iex/2024/34-101018.pdf
- IEX D-Limit / D-Peg: https://www.iex.io/products/equities/order-types/d-peg
- Previous FIN 556 projects (Fall 2025): https://github.com/uiuc-fin556-algo-market-micro-fall-2025
