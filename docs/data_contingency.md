# If we cannot get IEX DEEP+ data

Author: Yiqi (Yiqi Xu). Status: proposal for the team, 2026-11-28.

> **Update 2026-11-30: resolved.** The professor's archive (https://vpn2.fintech.illinois.edu/pcaps/, campus VPN) has IEX **DEEP** (price levels, no DEEP+) for every NASDAQ day, Feb 3 – Apr 30, 2025. We use DEEP for Q1, Q3 and Q4, and price-level arithmetic plus timing for Q2 (PROJECT_PLAN §4.3). Options B–D below are no longer needed. The rest of this note is kept for the record.

## Where we stand

- NASDAQ TotalView-ITCH for SPY, 2025-02-03 to 2025-04-30, is on the course VM.
- IEX HIST (DEEP / DEEP+ / TOPS downloads) has been paused since at least mid-November ("not currently available for direct download"). We have emailed IEX market data ops and asked the professor.
- The only real IEX data we have is DEEP (price levels) for SPY on 2022-08-01, with no NASDAQ data for that day.

## What needs which data

| | Needs order-by-order (DEEP+) | Works with IEX top of book |
|---|---|---|
| Q1 IEX response lag (`quote_lags.py`) | no | **yes** |
| Q2 D-Limit reprice vs. cancel (`order_fates.py`) | **yes** for direct attribution | indirect only (see Option B) |
| Q3 stale-quote lifetimes, sniped or not | for order-level fates | top-level lifetimes + IEX trades |
| Q4 latency sweep (Python `backtest.py`, Strategy Studio) | no | **yes** |

Everything except the order-level part of Q2 already runs on best bid/offer tables, so the code does not change between the options below; only the input does.

## Options, best first

**A. DEEP+ arrives** (HIST comes back, IEX ops replies, or the professor has archived captures). Full plan, no changes.

**B. IEX top of book for our NASDAQ dates (Feb–Apr 2025) from WRDS TAQ.**
- Daily TAQ quotes carry each exchange's own quote with a participant (exchange) timestamp; filter SPY, exchange `V` (IEX) and `Q` (NASDAQ). Use the participant timestamp, not the SIP timestamp.
- UIUC's WRDS access is limited to Gies faculty and PhD students, so the professor would have to run the pull. We can hand him the exact query.
- Keeps Q1, Q3 (top level) and Q4. Q2 becomes indirect: the share of IEX responses faster than 350µs is an upper bound on IEX-initiated repricing (a customer reacting to *this* NASDAQ move cannot be that fast, but one reacting to an earlier move elsewhere can).
- Bonus: TAQ goes back to 2020, which makes the **D-Limit before/after comparison** feasible at top-of-book level (Jul–Sep 2020 vs. Oct 2020–Jan 2021). A jump in the fast-response share after 2020-10-01 would be direct evidence for Q2. This could replace the order-level Q2.
- To check first: participant timestamp precision for IEX and NASDAQ in those years, and that IEX's participant timestamp is its matching-engine time.

**C. Move our dates to when Databento has both venues.**
- Databento has historical IEX TOPS (`IEXG.TOPS`, exchange timestamps in ns) but stopped live IEX TOPS on 2025-02-01, so its history probably ends before our NASDAQ window. It also has NASDAQ ITCH (`XNAS.ITCH`).
- If the professor's Databento access covers both, a week in January 2025 (or earlier) gives exchange-direct data for both venues. Same coverage of questions as B, better timestamps; needs a cost and date-range check.

**D. Last resort: one-day case study on 2022-08-01.** IEX DEEP pcap we already have (its messages carry event timestamps, which the course parser drops) plus NASDAQ quotes for that day from TAQ. Enough for a small Q1 and Q4 illustration, not for robust results.

## Who does what if we switch

- **Professor**: (1) any archived DEEP+ captures? (2) Databento `IEXG.TOPS` date range and cost; (3) or a WRDS TAQ pull (we write the query).
- **Aditi**: a small converter from TAQ or TOPS to our `bbo` Parquet format, and Strategy Studio tick files from it (level 1 only).
- **Yiqi**: rerun the same research code; Q2 switches to the fast-response share and, with TAQ, the D-Limit before/after comparison.
- **Qunbo**: no change; the strategy only needs level 1 of both venues.

## Decision

Agree a cut-off date as a team (suggest a few days from now). If DEEP+ is not in hand by then, ask the professor for B and C at the same time and use whichever arrives first.
