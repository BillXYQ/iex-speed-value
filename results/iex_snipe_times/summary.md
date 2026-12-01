# Improved IEX quotes: time until another trader trades against them

Event: the IEX SPY best bid (ask) moves to a better price (a new best price is added). Outcome, whichever comes first while it is still the best: sniped (a trade at that price that also reduces the displayed size there), outbid, withdrawn, or censored. Regular hours, DEEP event time. Definitions: `src/research/snipe.py`. Professor's suggestion: a speed measure from IEX data alone, since a trader reacting to IEX's own quote must pass the 350 µs inbound delay. With DEEP only we can't tell new orders from modifies (needs DEEP+).

| | 2022-08-01 | 2025-02-12 | 2025-04-07 | 2025-04-09 |
|---|---|---|---|---|
| improvements | 258,823 | 297,549 | 363,605 | 223,507 |
| sniped | 1,830 | 3,009 | 5,878 | 3,110 |
| share_sniped | 0.007 | 0.010 | 0.016 | 0.014 |
| share_outbid | 0.140 | 0.176 | 0.200 | 0.296 |
| share_withdrawn | 0.850 | 0.800 | 0.781 | 0.678 |
| share_censored | 0.003 | 0.014 | 0.003 | 0.011 |
| sniped_within_350us | 0.000 | 0.000 | 0.001 | 0.001 |
| sniped_within_500us | 0.000 | 0.000 | 0.001 | 0.001 |
| sniped_within_1000us | 0.000 | 0.001 | 0.003 | 0.002 |
| sniped_within_10000us | 0.002 | 0.002 | 0.009 | 0.007 |
| snipe_us_p10 | 1,849.959 | 2,126.532 | 545.783 | 616.141 |
| snipe_us_p50 | 59,115.603 | 66,151.448 | 7,844.203 | 8,426.670 |
| share_of_snipes_under_350us | 0.022 | 0.015 | 0.056 | 0.043 |
| peak_bin_us | 520.000 | 460.000 | 460.000 | 480.000 |

Histograms (one panel per day, same axes): `snipe_bars.png` (first 1.5 ms, 20 µs bins) and `snipe_bars_log.png` (all snipes, log-spaced bins from 10 µs to 1 s).

![](snipe_bars.png)
![](snipe_bars_log.png)

sniped_within_L = share of all improved quotes traded against within L µs. Peak = busiest 20 µs bin in 380–650 µs (only a few hundred snipes fall below 1 ms on a calm day, so the calm-day peaks are noisy).

![](snipe_hist.png)
![](sniped_within.png)
