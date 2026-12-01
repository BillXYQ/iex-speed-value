# IEX response to NASDAQ moves, SPY 2025-04-07

Events: NASDAQ best bid falls (ask rises) by ≥ 1¢ and leaves IEX's best bid (ask) above (below) it. IEX's quote is read 1000 µs before the move, so lags can be negative; window 5000 µs; 09:30–16:00 New York time. Lags use each exchange's own timestamps; see src/research/quote_lags.py. km_* = Kaplan-Meier (slow events not dropped); cond_* = among responses only (biased fast).

| | all events | first exposure only | crossed (takeable) |
|---|---|---|---|
| events | 102,117 | 57,722 | 1,334 |
| first_exposure_events | 57,722 | 57,722 | 4 |
| locked_events | 1,641 | 76 | 0 |
| crossed_events | 1,334 | 4 | 1,334 |
| outcome_responded | 81,731 | 41,241 | 1,054 |
| outcome_nasdaq_reverted | 13,864 | 12,178 | 3 |
| outcome_censored | 6,522 | 4,303 | 277 |
| responded_share | 0.8 | 0.7 | 0.8 |
| km_lag_us_p10 | -650.7 | -352.2 | -916.9 |
| km_lag_us_p25 | -151.6 | 98.7 | -731.0 |
| km_lag_us_p50 | 181.2 | 268.7 | 155.8 |
| km_lag_us_p75 | 637.1 | 862.6 | 3,527.5 |
| km_lag_us_p90 | nan | nan | nan |
| still_stale_at_L0 | 0.4 | 0.4 | 0.5 |
| still_stale_at_L100 | 0.3 | 0.4 | 0.5 |
| still_stale_at_L350 | 0.2 | 0.3 | 0.4 |
| still_stale_at_L1000 | 0.2 | 0.2 | 0.4 |
| early_share_of_responses | 0.4 | 0.3 | 0.6 |
| fast_share_of_responses | 0.7 | 0.7 | 0.7 |
| tie_share_of_responses | 0.0 | 0.0 | 0.0 |
| cond_lag_us_p50 | 117.0 | 179.8 | -421.7 |

## Who moved the exposed quote (share of responses in each speed bucket)

| resp_group                             |   before NASDAQ (< 0) |   0 to < 350µs |   ≥ 350µs |     n_all |
|:---------------------------------------|----------------------:|---------------:|----------:|----------:|
| level moved 1 tick back (D-Limit-like) |                 0.528 |          0.658 |     0.275 | 41364.000 |
| level removed (cancel-like)            |                 0.375 |          0.267 |     0.450 | 29253.000 |
| executed (sniped)                      |                 0.094 |          0.073 |     0.265 | 10755.000 |
| unclear                                |                 0.003 |          0.002 |     0.009 |   359.000 |

## Timing by responder (placebo: do plain cancels also come in under 350µs?)

| resp_group                             |        n |   p25_us |   p50_us |   p75_us |   share_before_nasdaq |   share_under_350us |
|:---------------------------------------|---------:|---------:|---------:|---------:|----------------------:|--------------------:|
| level moved 1 tick back (D-Limit-like) | 41364.00 |  -254.10 |    82.54 |   191.75 |                  0.41 |                0.86 |
| level removed (cancel-like)            | 29253.00 |  -455.83 |   123.11 |   478.31 |                  0.41 |                0.67 |
| executed (sniped)                      | 10755.00 |   -77.22 |   391.52 |   789.62 |                  0.28 |                0.47 |
| unclear                                |   359.00 |   -96.49 |   386.11 |  1185.64 |                  0.29 |                0.47 |

A fast share is an upper bound on IEX-initiated repricing: a customer reacting to an earlier signal elsewhere (ES, Arca, Cboe) can also arrive inside 350µs of this NASDAQ move.

Attribution method: DEEP price levels (no order IDs).

## Figures

![](lag_histogram.png)
![](stale_quote_survival.png)
![](lag_by_group.png)
