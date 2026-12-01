# When IEX's latencies changed, and which bumps they explain

Author: Yiqi (Yiqi Xu). Prompted by the professor's note to check when the speed bump / latency changed.

## Timeline

| Period | Inbound (orders → IEX) | Outbound (IEX → members, incl. DEEP/TOPS) | Source |
|---|---|---|---|
| Launch – early 2021 | 350 µs (coil) | 350 µs (coil) | IEX rule 11.510 as originally approved |
| 2021 – 2024 migration | 350 µs | 37 µs: the coil was removed from outbound messages; what remains is the Weehawken (NJ2) → Secaucus POP (NY5) distance | IEX, "Updating the IEX Exchange Architecture for 2021"; SEC approval order 34-91016 (2021) |
| 2024 data center migration (a few weeks) | 387 µs; routable orders more | 37 µs | SR-IEX-2024-17 (SEC 34-101018): matching engine moves from NJ2 (Weehawken) to NY6 (Secaucus), next to the POP |
| After the migration | 350 µs | negligible | same filing: "the duration of the outbound latency will become negligible after the data center migration" |

Migration dates: the start was set for Monday 2024-10-14 (SR-IEX-2024-18, SEC 34-101192), then postponed past 2024-10-21 with a new date to come by Trading Alert (SR-IEX-2024-22, SEC 34-101481). **We have not found the completion date in a public filing.** Our data show the outbound change had happened by 2025-02-12 (below), so all our 2025 days (Feb–Apr) are after the migration. To pin the date, check IEX Trading Alerts (late 2024) or one IEX day per month Oct 2024 – Jan 2025 with `scripts/speed_bump_peak.py`.

IEX's own inbound market data from other venues (what the CQI / D-Limit use) has never been delayed.

## What this explains in our results

- **Best-price lifetime peak** (`results/iex_speed_bump_peak/`): 485–490 µs on 2022-08-01 and 450–455 µs on 2025-02-12 and 2025-04-07. The 35 µs shift matches the 37 µs outbound latency removed in the migration: a trader reacting to IEX's own quote now sees it ~37 µs sooner. The rest ≈ 350 µs inbound + ~100 µs network and reaction.
- **Sniped stale quotes** (`results/quote_lags_*`): the executed group rises only after ~350 µs from the NASDAQ move (median 392 µs on 2025-04-07): takers' orders must pass the inbound 350 µs.
- **"Moved one tick back" spike at 170–180 µs** (both 2025 days, sharpest on quiet events): no speed bump in this path, consistent with IEX repricing D-Limit orders as soon as NASDAQ's data reaches it (NASDAQ's matching engine in Carteret → IEX in Secaucus) plus processing. Our reading; the path latency itself is not in a public source we have checked.
- **Snipes of improved IEX quotes** (`results/iex_snipe_times/`, IEX data only): the first trades against a new best price jump at 460–480 µs after it appears on both 2025 days, i.e. 350 µs inbound + ~120 µs for the fastest traders to see IEX's quote and send an order. The 2022 peak sits later (520–540 µs, with the 37 µs outbound delay then still in place) but rests on few snipes.
- **2022 extra bump near 975 µs** (≈ 2 × 487 µs): plausibly two reaction round trips; not tested.

## Sources
- IEX, Updating the IEX Exchange Architecture for 2021: https://www.iex.io/article/updating-the-iex-exchange-architecture-for-2021
- SEC 34-91016 (2021, outbound latency 350 → 37 µs): https://www.sec.gov/rule-release/34-91016
- SEC 34-101018 / SR-IEX-2024-17 (migration, outbound becomes negligible, 387 µs inbound during migration): https://sec.gov/files/rules/sro/iex/2024/34-101018.pdf
- SEC 34-101192 / SR-IEX-2024-18 (start date 2024-10-14): https://www.sec.gov/files/rules/sro/iex/2024/34-101192.pdf
- SEC 34-101481 / SR-IEX-2024-22 (start postponed past 2024-10-21): https://www.sec.gov/files/rules/sro/iex/2024/34-101481.pdf
