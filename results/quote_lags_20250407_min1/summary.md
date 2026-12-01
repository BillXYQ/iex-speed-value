# IEX response to NASDAQ moves, SPY 2025-04-07

Events: NASDAQ best bid falls (ask rises) by ≥ 1¢ and leaves IEX's best bid (ask) above (below) it. IEX's quote is read 1000 µs before the move, so lags can be negative; window 5000 µs; 09:30–16:00 New York time. Lags use each exchange's own timestamps; see src/research/quote_lags.py. km_* = Kaplan-Meier (slow events not dropped); cond_* = among responses only (biased fast).

| | all events | first exposure only | crossed (takeable) | quiet (1000 µs before) |
|---|---|---|---|---|
| events | 102,117 | 57,722 | 1,334 | 12,753 |
| first_exposure_events | 57,722 | 57,722 | 4 | 11,223 |
| locked_events | 1,641 | 76 | 0 | 14 |
| crossed_events | 1,334 | 4 | 1,334 | 25 |
| outcome_responded | 81,731 | 41,241 | 1,054 | 8,676 |
| outcome_nasdaq_reverted | 13,864 | 12,178 | 3 | 2,155 |
| outcome_censored | 6,522 | 4,303 | 277 | 1,922 |
| responded_share | 0.8 | 0.7 | 0.8 | 0.7 |
| km_lag_us_p10 | -650.7 | -352.2 | -916.9 | 142.1 |
| km_lag_us_p25 | -151.6 | 98.7 | -731.0 | 178.2 |
| km_lag_us_p50 | 181.2 | 268.7 | 155.8 | 391.6 |
| km_lag_us_p75 | 637.1 | 862.6 | 3,527.5 | 2,349.8 |
| km_lag_us_p90 | nan | nan | nan | nan |
| still_stale_at_L0 | 0.4 | 0.4 | 0.5 | 0.5 |
| still_stale_at_L100 | 0.3 | 0.4 | 0.5 | 0.5 |
| still_stale_at_L350 | 0.2 | 0.3 | 0.4 | 0.4 |
| still_stale_at_L1000 | 0.2 | 0.2 | 0.4 | 0.3 |
| early_share_of_responses | 0.4 | 0.3 | 0.6 | 0.0 |
| fast_share_of_responses | 0.7 | 0.7 | 0.7 | 0.6 |
| tie_share_of_responses | 0.0 | 0.0 | 0.0 | 0.0 |
| cond_lag_us_p50 | 117.0 | 179.8 | -421.7 | 193.7 |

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

## Busy vs. quiet: drop events where either venue's top of book moved just before

Quiet at W = no best bid/offer update (price or size) on NASDAQ or IEX in the W µs before the NASDAQ move (`add_busy_columns`).

|   window_us |    events |   share_of_all |   crossed |   km_lag_us_p50 |   early_share |   fast_share |   share level moved 1 tick back (D-Limit-like) |   share level removed (cancel-like) |   share executed (sniped) |   share unclear |
|------------:|----------:|---------------:|----------:|----------------:|--------------:|-------------:|-----------------------------------------------:|------------------------------------:|--------------------------:|----------------:|
|     250.000 | 26585.000 |          0.260 |   278.000 |         278.096 |         0.264 |        0.686 |                                          0.520 |                               0.360 |                     0.116 |           0.004 |
|     500.000 | 17540.000 |          0.172 |    85.000 |         357.544 |         0.130 |        0.650 |                                          0.566 |                               0.321 |                     0.111 |           0.002 |
|    1000.000 | 12753.000 |          0.125 |    25.000 |         391.584 |         0.000 |        0.636 |                                          0.626 |                               0.269 |                     0.104 |           0.001 |
|    2000.000 | 10216.000 |          0.100 |     5.000 |         325.905 |         0.000 |        0.672 |                                          0.649 |                               0.252 |                     0.098 |           0.000 |

Attribution method: DEEP price levels (no order IDs).

## Figures

![](lag_histogram.png)
![](stale_quote_survival.png)
![](lag_by_group.png)
![](lag_by_group_quiet.png)
