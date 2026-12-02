# Day comparison (SPY, 2025)

Built by `scripts/compare_days.py` from the aggregate results in `results/` (no raw data). Shares are fractions shown as %. Sources per row: iex_bbo_D, quote_lags_D_min1 (all events and quiet = no top-of-book update on either venue in the 1 ms before), py_sweep_D (net $ after base fees, one day), iex_snipe_times, iex_speed_bump_peak.

| | 2025-02-12 | 2025-04-07 | 2025-04-09 |
|---|---|---|---|
| type | calm | volatile | volatile |
| note | CPI day | −5% to +3% intraday, VIX 60 | tariff pause, S&P +9.5% |
| IEX spread median (¢) | 5 | 81 | 58 |
| IEX BBO updates/min | 3,142 | 2,436 | 1,531 |
| NASDAQ moves exposing IEX | 33,163 | 102,117 | 46,088 |
| crossed (takeable) | 15 | 1,334 | 207 |
| KM median lag µs (all) | 184 | 181 | 285 |
| KM median lag µs (quiet 1 ms) | 528 | 392 | 831 |
| quiet share | 9.9% | 12.5% | 7.7% |
| sniped share of responses | 5.8% | 13.2% | 14.1% |
| moved-1-tick share | 44.4% | 50.6% | 39.2% |
| taker signals N=1¢ | 17 | 439 | 132 |
| taker signals N=3¢ | 2 | 150 | 41 |
| net $ N=3¢, L=0 | $0.21 | $281.62 | $54.45 |
| net $ N=3¢, L=350µs | $0.00 | $209.69 | $60.69 |
| net $ N=3¢, L=2 ms | $0.00 | $245.83 | $72.67 |
| net $ N=3¢, L=10 ms | $0.00 | $138.76 | −$3.60 |
| fill rate N=3¢: L=0 → 2 ms → 10 ms | 0.50 → 0.00 → 0.00 | 0.85 → 0.51 → 0.22 | 0.83 → 0.38 → 0.13 |
| fill rate halves by, N=3¢ (µs) | too few trades | 5,000 | 2,000 |
| net $ cliff N=3¢: L_50 / L_0 | too few trades | 5,000 / beyond grid | 10,000 / 10,000 µs |
| quiet share of net $, N=3¢, L=0 | 0.0% | 4.0% | 6.4% |
| quiet taker signals N=1¢ | 0 | 10 | 4 |
| improved quotes sniped | 1.0% | 1.6% | 1.4% |
| snipe peak (µs) | 460 | 460 | 480 |
| best-price lifetime peak (µs) | 450 | 450 | 455 |

## Q4 by day type (N = 3¢, base fees, summed over the days of each type)

Net $ at L = 0 / 350 µs / 2 ms / 5 ms / 10 ms; fill rate = filled orders / signals, pooled. Quiet share = net $ from signals with no top-of-book update on either venue in the 1 ms before, at L = 0.

| type | days | signals | net L=0 | net 350 µs | net 2 ms | net 5 ms | net 10 ms | fill rate (same L) | quiet share |
|---|---|---|---|---|---|---|---|---|---|
| calm | 1 | 2 | $0.21 | $0.00 | $0.00 | $0.00 | $0.00 | 0.50 → 0.00 → 0.00 → 0.00 → 0.00 | 0.0% |
| volatile | 2 | 191 | $336.07 | $270.39 | $318.49 | $174.11 | $135.15 | 0.85 → 0.74 → 0.48 → 0.34 → 0.20 | 4.4% |
