# IEX response to NASDAQ moves, SPY 2025-02-12

Events: NASDAQ best bid falls (ask rises) by ≥ 1¢ and leaves IEX's best bid (ask) above (below) it. IEX's quote is read 1000 µs before the move, so lags can be negative; window 5000 µs; 09:30–16:00 New York time. Lags use each exchange's own timestamps; see src/research/quote_lags.py. km_* = Kaplan-Meier (slow events not dropped); cond_* = among responses only (biased fast).

| | all events | first exposure only | crossed (takeable) | quiet (1000 µs before) |
|---|---|---|---|---|
| events | 33,163 | 28,798 | 15 | 3,293 |
| first_exposure_events | 28,798 | 28,798 | 0 | 3,102 |
| locked_events | 277 | 40 | 0 | 8 |
| crossed_events | 15 | 0 | 15 | 0 |
| outcome_responded | 26,072 | 22,229 | 15 | 1,916 |
| outcome_censored | 4,452 | 4,006 | 0 | 1,019 |
| outcome_nasdaq_reverted | 2,639 | 2,563 | 0 | 358 |
| responded_share | 0.8 | 0.8 | 1.0 | 0.6 |
| km_lag_us_p10 | -535.1 | -455.2 | -872.8 | 174.3 |
| km_lag_us_p25 | -63.4 | 6.6 | -790.9 | 181.0 |
| km_lag_us_p50 | 183.9 | 198.1 | -125.6 | 527.5 |
| km_lag_us_p75 | 601.7 | 652.5 | 885.9 | nan |
| km_lag_us_p90 | nan | nan | 1,347.5 | nan |
| still_stale_at_L0 | 0.4 | 0.4 | 0.3 | 0.6 |
| still_stale_at_L100 | 0.3 | 0.3 | 0.3 | 0.6 |
| still_stale_at_L350 | 0.2 | 0.2 | 0.3 | 0.4 |
| still_stale_at_L1000 | 0.2 | 0.2 | 0.1 | 0.4 |
| early_share_of_responses | 0.4 | 0.3 | 0.7 | 0.0 |
| fast_share_of_responses | 0.8 | 0.7 | 0.7 | 0.7 |
| tie_share_of_responses | 0.0 | 0.0 | 0.0 | 0.0 |
| cond_lag_us_p50 | 154.6 | 158.6 | -125.6 | 197.3 |

## Who moved the exposed quote (share of responses in each speed bucket)

| resp_group                             |   before NASDAQ (< 0) |   0 to < 350µs |   ≥ 350µs |     n_all |
|:---------------------------------------|----------------------:|---------------:|----------:|----------:|
| level removed (cancel-like)            |                 0.503 |          0.335 |     0.766 | 12956.000 |
| level moved 1 tick back (D-Limit-like) |                 0.438 |          0.617 |     0.152 | 11563.000 |
| executed (sniped)                      |                 0.058 |          0.047 |     0.079 |  1525.000 |
| unclear                                |                 0.000 |          0.001 |     0.003 |    28.000 |

## Timing by responder (placebo: do plain cancels also come in under 350µs?)

| resp_group                             |        n |   p25_us |   p50_us |   p75_us |   share_before_nasdaq |   share_under_350us |
|:---------------------------------------|---------:|---------:|---------:|---------:|----------------------:|--------------------:|
| level removed (cancel-like)            | 12956.00 |  -231.76 |   192.23 |   454.08 |                  0.36 |                0.63 |
| level moved 1 tick back (D-Limit-like) | 11563.00 |  -157.20 |   136.23 |   178.88 |                  0.35 |                0.92 |
| executed (sniped)                      |  1525.00 |  -206.03 |   185.00 |   414.49 |                  0.35 |                0.68 |
| unclear                                |    28.00 |   171.23 |   670.83 |  1266.98 |                  0.11 |                0.36 |

A fast share is an upper bound on IEX-initiated repricing: a customer reacting to an earlier signal elsewhere (ES, Arca, Cboe) can also arrive inside 350µs of this NASDAQ move.

## Busy vs. quiet: drop events where either venue's top of book moved just before

Quiet at W = no best bid/offer update (price or size) on NASDAQ or IEX in the W µs before the NASDAQ move (`add_busy_columns`).

|   window_us |   events |   share_of_all |   crossed |   km_lag_us_p50 |   early_share |   fast_share |   share level moved 1 tick back (D-Limit-like) |   share level removed (cancel-like) |   share executed (sniped) |   share unclear |
|------------:|---------:|---------------:|----------:|----------------:|--------------:|-------------:|-----------------------------------------------:|------------------------------------:|--------------------------:|----------------:|
|     250.000 | 6132.000 |          0.185 |     2.000 |         337.137 |         0.264 |        0.738 |                                          0.491 |                               0.409 |                     0.098 |           0.001 |
|     500.000 | 4129.000 |          0.125 |     1.000 |         514.297 |         0.087 |        0.675 |                                          0.542 |                               0.346 |                     0.112 |           0.001 |
|    1000.000 | 3293.000 |          0.099 |     0.000 |         527.534 |         0.000 |        0.661 |                                          0.586 |                               0.293 |                     0.122 |         nan     |
|    2000.000 | 2861.000 |          0.086 |     0.000 |         512.981 |         0.000 |        0.669 |                                          0.585 |                               0.295 |                     0.120 |         nan     |

Attribution method: DEEP price levels (no order IDs).

## Figures

![](lag_histogram.png)
![](stale_quote_survival.png)
![](lag_by_group.png)
![](lag_by_group_quiet.png)
