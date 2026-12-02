# Strategy Spec v2: Stale-Quote Taker on IEX (team's common backtest)

From: Yiqi (Yiqi Xu). Status: **v2, agreed 2026-12-01**. Each of us runs this same strategy with the same Python backtester on our own 3 days; the report combines all 9 days.
Purpose: one simple taking strategy whose **reaction latency** we sweep to find where it stops paying after fees (Q4). The result is the PnL-vs-latency curve, not a profitable strategy.

Changes from v1: the Python event-level backtester (`src/research/backtest.py`) replaces Strategy Studio as the common backtest (the professor OK'd our own backtester); data is IEX DEEP (price levels), not DEEP+; latency grid extended to 10 ms; per-day outputs fixed so 9 days can be merged.

## 1. Idea

NASDAQ moves first. For a short time IEX still shows the old price. Buy the stale IEX offer (or sell into the stale IEX bid), then hedge on NASDAQ. Our order has to pass IEX's **350 µs inbound speed bump**, so the stale quote must survive `L + 350 µs`, where `L` is our own reaction latency.

## 2. Data

- SPY, one trading day at a time, Feb–Apr 2025: IEX DEEP pcap + NASDAQ TotalView-ITCH (professor's archive or Box). After IEX's 2024 data-center move only the 350 µs **inbound** delay applies.
- Input: two best bid/offer tables, `{parsed}/iex/DATE/SPY_bbo.parquet` and `{parsed}/nasdaq/DATE/SPY_bbo.parquet`, in the shared format (`docs/data_format.md`).
- Clocks: exchange timestamps on both venues (IEX DEEP message event time, NASDAQ ITCH timestamp). Don't use capture times (the professor's IEX tick files' first column is 37 s ahead).
- Trading window: 09:30:30–15:59:00 New York time.

## 3. Signal

On every NASDAQ best bid/offer update at `t0`, using the IEX quote in force at `t0`:

| Side | Condition | Edge per share |
|---|---|---|
| Buy on IEX | IEX ask ≤ NASDAQ bid − `N` ticks | NASDAQ bid − IEX ask |
| Sell on IEX | IEX bid ≥ NASDAQ ask + `N` ticks | IEX bid − NASDAQ ask |

`N` = minimum edge in cents (1 tick = 1¢).

## 4. Orders

1. **IEX leg:** IOC limit at the stale IEX price, size ≤ 100 shares and ≤ the displayed size. It reaches IEX's book at `t0 + L + 350 µs` and fills against IEX's best price then, if at or better than the limit, up to the displayed size there.
2. **NASDAQ hedge:** at `fill time + L`, at NASDAQ's best price if within 1 tick of the signal price; otherwise retry every 1 ms for up to 100 ms, then flatten at the best price however bad.
3. One order per side in flight (from `t0` until the hedge is done). The same IEX quote spell is never taken twice.

Simplifications (say them in the report): top of book only, no market impact, NASDAQ hedges fill in full at the top price, nobody else competes for the stale quote.

## 5. Grid (same for everyone)

- `N` = 1, 2, 3, 4 ¢
- `L` = 0, 25, 50, 100, 200, 350, 500, 1,000, 2,000, 5,000, 10,000 µs (the script's default)

## 6. Fees

`config/fees.yaml`, all four scenarios are computed for every run:

| Scenario | IEX take | NASDAQ take | SEC Section 31 on sells |
|---|---|---|---|
| `base` (main) | $0.0030 | $0.0030 | $27.80 per $1M (≈1.6¢/share at ~$580) |
| `iex_tier2` | $0.0022 | $0.0030 | yes |
| `no_sec31` | $0.0030 | $0.0030 | no (the rule from 2025-05-14) |
| `zero` | 0 | 0 | no |

Round trip under `base` ≈ 2.2¢/share, so N ≥ 3¢ is needed to profit.

## 7. How to run one day

Paths come from `config/config.local.yaml` (copy `config/config.example.yaml`) or the `IEX_SPEED_RAW_DATA` env var. Download how-to: `docs/data_download.md`. Each command is resumable: run it again until it prints done.

```
python3 scripts/iex_deep_extract.py --date YYYYMMDD
python3 scripts/nasdaq_itch_extract.py --date YYYYMMDD
python3 scripts/py_latency_sweep.py --date YYYYMMDD
```

Optional, for Q1–Q3 on your days: `scripts/quote_lags.py --date YYYYMMDD`, `scripts/snipe_times.py --dates …`.

## 8. What to share per day (for the 9-day merge)

The folder `results/py_sweep_YYYYMMDD/`: `sweep.csv` (one row per `L` × `N`: signals, filled orders, fill rate, shares, gross PnL, net PnL under each fee scenario, hedge outcomes), `sweep_quiet.csv` (same, only signals with no top-of-book update on either venue in the 1 ms before), `summary.md` and the charts. These are aggregates, so they can go anywhere. Parsed NASDAQ tables stay inside the team, never in a public repo.

Also say which day type you think it is (calm / medium / volatile) and anything unusual that happened that day.

## 9. How we report

Per day and combined over 9 days, by day type: net PnL vs `L` for each `N` (`base` and `no_sec31`), fill rate vs `L`, and the cliff (`L_50`: PnL halves vs `L` = 0; `L_0`: PnL reaches zero; none if not profitable at `L` = 0). Busy vs quiet from `sweep_quiet.csv`.
