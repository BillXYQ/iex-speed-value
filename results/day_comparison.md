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
| net $ N=3¢, L=0 | $0.21 | $281.62 | $54.45 |
| net $ N=3¢, L=350µs | $0.00 | $209.69 | $60.69 |
| fill rate N=3¢: L=0 → 1 ms | 0.50 → 0.00 | 0.85 → 0.61 | 0.83 → 0.54 |
| quiet taker signals N=1¢ | 0 | 10 | 4 |
| improved quotes sniped | 1.0% | 1.6% | 1.4% |
| snipe peak (µs) | 460 | 460 | 480 |
| best-price lifetime peak (µs) | 450 | 450 | 455 |
