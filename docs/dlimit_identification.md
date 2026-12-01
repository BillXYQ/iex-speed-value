# Telling D-Limit repricing apart from user actions in DEEP+

Author: Yiqi (Yiqi Xu). Status: desk research, to be checked on the first real DEEP+ file.
Question: DEEP+ does not say *who* changed or removed an order. How can we separate IEX's D-Limit repricing from users' own cancels and replaces?

## 1. What the feed tells us

DEEP+ v1.06 (updated 2026-10-08):
- **Order Modify (M)**: "A displayed order that had its Price, Size, or Priority component changed as a result of user or system action." It references the Order ID of the original Add Order. Modify Flags bit 0: `0 = Reset Priority`, `1 = Maintain Priority`.
- **Order Delete (R)**: "removed from the IEX Book ... caused by user request or due to an internal system action."
- **Order Executed (L)**: the execution price "may differ from the original displayed price of the order, due to system price improvement or price sliding."
- Only **displayed** orders appear. Non-displayed orders, the hidden part of reserve orders, and all pegged orders (Rule 11.190(b)(8)(H): "Pegged orders are always non-displayed") are invisible. D-Peg is therefore out of scope.
- Add Order carries no order-type field, so we **cannot see which orders are D-Limit**.

So the actor is never labeled. We have to infer it from the price, the timing and the pattern.

## 2. What can change a displayed order's price (IEX Rule Book, 2026-11-27)

| Source | What happens | Priority |
|---|---|---|
| **User Cancel/Replace** (Rule 11.190(d)) | User changes limit price, quantity or minimum quantity. Changing any other term requires cancel + new order | New timestamp on a price change or size increase; kept on a size decrease (11.220(a)(1)(C)(i)–(iii), (a)(3)) |
| **D-Limit adjustment** (11.190(b)(7)) | When quote instability (the "crumbling quote", CQI) is determined at a price level, a D-Limit buy (sell) resting at or above (below) that level is moved to **1 MPV less aggressive than that level** | New timestamp (11.190(b)(7)(F)) |
| **D-Limit opt-in re-price** (11.190(b)(7)(E)) | If the adjusted order is still less aggressive than the NBB (NBO) **10 ms** after the latest instability determination, it is moved back to the less aggressive of its limit and the NBB (NBO) | New timestamp |
| **D-Limit opt-in cancel** (same rule) | Same trigger, but the order is cancelled | — (Delete) |
| **Display-price sliding** (11.190(h)) | Keeps displayed prices from locking/crossing protected quotes. Otherwise "IEX will ... never re-price a displayed order already posted on the Order Book to a less aggressive price" | New timestamp (11.220(a)(1)(C)(vi), (a)(4)) |
| **Reserve replenishment** | Displayed portion refilled from reserve | New timestamp (11.220(a)(1)(C)(v)) |

Key consequence: **my earlier guess was wrong.** Users *can* reprice an order with a Cancel/Replace, and DEEP+ describes Modify as covering both user and system price changes. So "same order ID, new price" does **not** by itself mean D-Limit. (Whether a user Cancel/Replace keeps the DEEP+ Order ID or shows up as Delete + Add is not stated explicitly; the Modify definition implies the former. Check on real data.)

## 3. Quote instability facts that matter for us

- Inputs are protected quotes from eleven "Signal Exchanges" including **XNGS (NASDAQ)**, plus IEX's own quote (11.190(g)).
- Determinations are made separately for the bid and the offer; each lasts **2 ms** at that price level; a new one on the same side needs **≥ 250 µs** since the last.
- It is rare: on average on 1.64 s per symbol per day (0.007% of regular hours) in Sep 2019, and 0.021%–0.125% in Q4 2019 – Apr 2020 (SEC approval, 85 FR, 2020-09-01).
- After the adjustment the order **does not revert** when the CQI turns off, unless it is adjusted again, opted in to re-price/cancel, or slid.

## 4. Fingerprints we can use

A D-Limit adjustment should look like this in DEEP+ (all testable):

1. **Modify, price less aggressive by moving to exactly one tick beyond a price level**, usually the NBB−1¢ for bids (NBO+1¢ for asks), with **priority reset** (flag bit 0 = 0) and size unchanged.
2. **Batched**: every D-Limit order on that side at or through the unstable level is adjusted by the same determination, so several order IDs get modified **at the same `ts_exch_ns`**. A user's own replace is usually one order at a time.
3. **Early relative to NASDAQ**: the CQI predicts the move, so the adjustment happens just *before* or right at the NASDAQ/NBBO change (negative or small lags; `quote_lags.py` reads IEX's quote 1 ms before the move so these are not dropped). A user reacting to *this* NASDAQ change goes through the **350 µs inbound speed bump** and cannot arrive sooner. **But this is only an upper bound on IEX's share**: a user reacting to an earlier signal elsewhere (ES futures, NYSE Arca as SPY's listing venue, Cboe) can send a cancel before NASDAQ moves and have it land inside the 350 µs window. Timing is therefore a check on the fingerprints, not a separate proof.
4. **Follow-up 10 ms later** (opt-in users only): a Modify back to the NBB/NBO (more aggressive) or a Delete on the same Order ID about 10 ms after the adjustment.
5. Display-price sliding is the other system reprice. It is distinguishable because it never makes a resting displayed order less aggressive.

User actions, by contrast:
- **Delete** with no batch and no matching CQI-style modify → cancel (user, or D-Limit opt-in cancel if ~10 ms after an adjustment).
- **Modify, size down, priority kept** → user partial cancel.
- **Modify, price change, not batched, ≥ 350 µs after the triggering NASDAQ move** → likely user replace.

## 5. Classification used by the order-fate code (`src/research/order_fates.py`)

| Label | Rule (first match wins) |
|---|---|
| `add`, `execute`, `clear` | As on the feed |
| `dlimit_adjust` (high confidence) | Modify, price less aggressive, size unchanged, priority reset, part of a batch of ≥ 2 same-side such modifies within `batch_window_ns` (default 0 = same timestamp) |
| `dlimit_adjust_single` (low confidence) | Same move, not in a batch, but new price = NBB−1¢ / NBO+1¢ just before. A market maker's own cancel/replace one tick back looks identical, so report this tier separately |
| `dlimit_optin_reprice` | Modify, price more aggressive, 10 ms (± 1 ms) after a `dlimit_adjust(_single)` of the same order life |
| `dlimit_optin_cancel` | Delete 10 ms (± 1 ms) after a `dlimit_adjust(_single)` of the same order life |
| `partial_cancel` | Modify, size down, price unchanged |
| `size_increase` | Modify, size up, price unchanged (reserve refill or user increment) |
| `reprice_other` | Any other Modify with a price change (user replace, display-price sliding, or an unbatched D-Limit move) |
| `cancel` | Any other Delete |
| `modify_other` | Modify with no price or size change |

Order IDs can be reused after a Delete (DEEP+ spec), so each `add` starts a new "life" of that ID.

Sensitivity checks (`scripts/order_fates.py --no-batch`, `--no-nbbo`, `--batch-window-ns`, `--optin-ms`, `--tol-ms`): report how many events move between labels.

Checks to run on the first real DEEP+ day, before trusting the labels:
1. Does a user Cancel/Replace show up as a Modify on the same Order ID, or as Delete + Add?
2. Does one Signal determination stamp all its modifies with the same `ts_exch_ns`, or a few hundred ns apart? If apart, set `--batch-window-ns` (e.g. 5–10 µs).
3. The opt-in window: the rule counts 10 ms from the *latest* determination, and determinations can repeat (≥ 250 µs apart), so follow-ups may land later than 10 ms after the first adjustment. Plot the gap from `dlimit_adjust` to the next event on the same order and set `--optin-ms` / `--tol-ms` from the peak.
4. Placebo: `quote_lags.py` writes `timing_by_group.csv`. If plain `cancel` responses also cluster under 350 µs, there is an earlier common signal or a clock offset.

Caveats: a user could mimic the D-Limit pattern (hence the two tiers); IEX and NASDAQ clocks need a documented comparability check; NBB here means the NBBO built from our data (IEX + NASDAQ only), not the full SIP, so when Arca or Cboe is a tick better than NASDAQ a real D-Limit move can miss the one-tick test (it is missed, not mislabelled).

## 5b. With DEEP only (our Feb–Apr 2025 data)

DEEP shows the total displayed size at each price, not orders. A D-Limit adjustment then looks like this, inside **one** IEX event (same timestamp, event flag set on its last message):
- size at the stale price p drops, and
- size at p − 1 tick (bid; p + 1 tick for an offer) rises by about the same amount, and
- no trade report at p covers the drop.

`quote_lags.attribute_levels` labels each IEX response this way: `executed` if a trade at p in the same event covers at least half the drop, else `shift_one_tick` if the size added one tick back covers at least half of the rest, else `removed` (cancel-like). What we lose compared with DEEP+:
- a user cancel/replace one tick back in the same event looks identical, so `shift_one_tick` is an **upper bound** on D-Limit;
- batches can't be counted order by order, and size added one tick back by an unrelated new order is mixed in;
- with the course parser's tick file the "same event" is only the same IEX-TP packet send time, which is coarser. A proper DEEP decoder should keep each message's event timestamp.

Read it together with the timing check (share faster than 350µs after the NASDAQ move), which is also an upper bound.

## 6. Other consequences for the project

- DEEP+ spec history starts 2024-09-03 (v1.00); v1.02 (2025-01-14) updated the overview "for the feed launch". **DEEP+ does not exist for 2020**, so the D-Limit before/after stretch goal could only use DEEP (price levels), where modifies and deletes are not visible. Treat it as aggregate-level only.
- The CQI uses NASDAQ as one of eleven inputs, so NASDAQ alone will not explain every adjustment.

## Sources

- IEX DEEP+ Specification v1.06: https://www.iex.io/documents/iex-deep-plus-specification
- IEX Exchange Rule Book (2026-11-27), Rules 11.190(b)(7), (b)(8), (d), (g), (h), 11.220: https://www.iex.io/documents/iex-exchange-rule-book
- SEC approval of D-Limit, 85 FR (2020-09-01): https://www.govinfo.gov/content/pkg/FR-2020-09-01/pdf/2020-19204.pdf
- IEX, D-Limit hit rates / cancel-reprice option: https://iex.io/article/d-limit-hit-rates-are-better-than-ever
- IEX D-Limit product page: https://www.iex.io/products/equities/order-types/d-limit
