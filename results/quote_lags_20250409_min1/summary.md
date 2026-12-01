# IEX response to NASDAQ moves, SPY 2025-04-09

Events: NASDAQ best bid falls (ask rises) by ≥ 1¢ and leaves IEX's best bid (ask) above (below) it. IEX's quote is read 1000 µs before the move, so lags can be negative; window 5000 µs; 09:30–16:00 New York time. Lags use each exchange's own timestamps; see src/research/quote_lags.py. km_* = Kaplan-Meier (slow events not dropped); cond_* = among responses only (biased fast).

| | all events | first exposure only | crossed (takeable) | quiet (1000 µs before) |
|---|---|---|---|---|
| events | 46,088 | 25,481 | 207 | 3,535 |
| first_exposure_events | 25,481 | 25,481 | 1 | 2,823 |
| locked_events | 551 | 87 | 0 | 20 |
| crossed_events | 207 | 1 | 207 | 4 |
| outcome_responded | 35,175 | 17,674 | 189 | 2,095 |
| outcome_censored | 6,359 | 3,920 | 18 | 969 |
| outcome_nasdaq_reverted | 4,554 | 3,887 | 0 | 471 |
| responded_share | 0.8 | 0.7 | 0.9 | 0.6 |
| km_lag_us_p10 | -616.1 | -385.3 | -833.5 | 175.0 |
| km_lag_us_p25 | -97.9 | 121.5 | -681.9 | 226.5 |
| km_lag_us_p50 | 284.9 | 420.0 | -157.5 | 831.0 |
| km_lag_us_p75 | 1,401.8 | 2,901.2 | 1,147.4 | nan |
| km_lag_us_p90 | nan | nan | 3,976.8 | nan |
| still_stale_at_L0 | 0.5 | 0.5 | 0.4 | 0.7 |
| still_stale_at_L100 | 0.4 | 0.5 | 0.3 | 0.6 |
| still_stale_at_L350 | 0.3 | 0.4 | 0.3 | 0.5 |
| still_stale_at_L1000 | 0.3 | 0.3 | 0.2 | 0.4 |
| early_share_of_responses | 0.4 | 0.3 | 0.6 | 0.0 |
| fast_share_of_responses | 0.7 | 0.6 | 0.7 | 0.5 |
| tie_share_of_responses | 0.0 | 0.0 | 0.0 | 0.0 |
| cond_lag_us_p50 | 154.8 | 194.3 | -246.8 | 353.0 |

## Who moved the exposed quote (share of responses in each speed bucket)

| resp_group                             |   before NASDAQ (< 0) |   0 to < 350µs |   ≥ 350µs |     n_all |
|:---------------------------------------|----------------------:|---------------:|----------:|----------:|
| level removed (cancel-like)            |                 0.467 |          0.394 |     0.521 | 16267.000 |
| level moved 1 tick back (D-Limit-like) |                 0.414 |          0.517 |     0.249 | 13789.000 |
| executed (sniped)                      |                 0.117 |          0.087 |     0.221 |  4973.000 |
| unclear                                |                 0.002 |          0.002 |     0.009 |   146.000 |

## Timing by responder (placebo: do plain cancels also come in under 350µs?)

| resp_group                             |        n |   p25_us |   p50_us |   p75_us |   share_before_nasdaq |   share_under_350us |
|:---------------------------------------|---------:|---------:|---------:|---------:|----------------------:|--------------------:|
| level removed (cancel-like)            | 16267.00 |  -332.84 |   171.25 |   509.36 |                  0.38 |                0.64 |
| level moved 1 tick back (D-Limit-like) | 13789.00 |  -259.90 |   110.49 |   262.24 |                  0.40 |                0.80 |
| executed (sniped)                      |  4973.00 |  -147.71 |   352.26 |   762.27 |                  0.31 |                0.50 |
| unclear                                |   146.00 |   194.31 |   779.43 |  2121.47 |                  0.18 |                0.34 |

A fast share is an upper bound on IEX-initiated repricing: a customer reacting to an earlier signal elsewhere (ES, Arca, Cboe) can also arrive inside 350µs of this NASDAQ move.

## Busy vs. quiet: drop events where either venue's top of book moved just before

Quiet at W = no best bid/offer update (price or size) on NASDAQ or IEX in the W µs before the NASDAQ move (`add_busy_columns`).

|   window_us |   events |   share_of_all |   crossed |   km_lag_us_p50 |   early_share |   fast_share |   share level removed (cancel-like) |   share level moved 1 tick back (D-Limit-like) |   share executed (sniped) |   share unclear |
|------------:|---------:|---------------:|----------:|----------------:|--------------:|-------------:|------------------------------------:|-----------------------------------------------:|--------------------------:|----------------:|
|     250.000 | 9348.000 |          0.203 |    37.000 |         443.850 |         0.341 |        0.638 |                               0.451 |                                          0.397 |                     0.149 |           0.003 |
|     500.000 | 5727.000 |          0.124 |    17.000 |         617.139 |         0.210 |        0.582 |                               0.432 |                                          0.427 |                     0.138 |           0.003 |
|    1000.000 | 3535.000 |          0.077 |     4.000 |         831.027 |         0.000 |        0.500 |                               0.386 |                                          0.474 |                     0.139 |           0.001 |
|    2000.000 | 2515.000 |          0.055 |     1.000 |         632.599 |         0.000 |        0.541 |                               0.366 |                                          0.502 |                     0.131 |           0.002 |

Attribution method: DEEP price levels (no order IDs).

## Figures

![](lag_histogram.png)
![](stale_quote_survival.png)
![](lag_by_group.png)
![](lag_by_group_quiet.png)
