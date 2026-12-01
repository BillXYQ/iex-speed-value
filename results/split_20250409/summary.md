# SPY 2025-04-09: before vs. after 13:18 New York (tariff-pause post)

Same definitions as the per-day results (quote_lags, py_sweep at L = 0, snipe_times); rates per hour because the two parts differ in length. Built by `scripts/split_day.py`.

| | before (09:30–13:18) | after (13:18–16:00) |
|---|---|---|
| hours | 3.8 | 2.7 |
| IEX spread median (¢) | 57 | 63 |
| IEX BBO updates per hour | 64,577 | 130,229 |
| NASDAQ moves exposing IEX per hour | 3,433 | 12,238 |
| crossed (takeable) per hour | 10 | 62 |
| KM median lag µs (all) | 312 | 275 |
| KM median lag µs (quiet 1 ms) | 793 | 847 |
| quiet share | 7.8% | 7.6% |
| sniped share of responses | 17.5% | 12.8% |
| moved-1-tick share of responses | 47.0% | 36.2% |
| taker signals per hour, N=1¢, L=0 | 9 | 36 |
| net $ after base fees, N=1¢, L=0 | $-2.37 | $0.17 |
| taker signals per hour, N=3¢, L=0 | 2 | 13 |
| net $ after base fees, N=3¢, L=0 | $7.58 | $46.87 |
| improved quotes per hour | 21,655 | 52,303 |
| improved quotes sniped | 1.2% | 1.5% |
| sniped within 1 ms | 0.1% | 0.3% |
| snipe peak (µs) | 500 | 460 |

![](day_profile.png)
