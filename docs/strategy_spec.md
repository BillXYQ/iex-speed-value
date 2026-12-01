# Strategy Spec v1: Stale-Quote Taker on IEX

From: Yiqi (Yiqi Xu), for Qunbo (Strategy Studio). Status: draft v1, open to changes.
Purpose: one simple taking strategy whose **reaction latency** we sweep to find where it stops paying after fees (research question Q4). Simplicity beats PnL: the result is the PnL-vs-latency curve, not a profitable strategy.

## 1. Idea

NASDAQ moves first. For a short time IEX still shows the old price. Buy the stale IEX offer (or sell into the stale IEX bid), then hedge immediately on NASDAQ. Our order to IEX has to pass IEX's **350µs inbound speed bump**, so the stale quote must survive at least `L + 350µs`, where `L` is our reaction latency. D-Limit orders that IEX reprices inside that window escape us. How often that happens is part of what we want to measure.

## 2. Data and setup

- Symbol SPY; IEX DEEP+ and NASDAQ ITCH merged tick files (Aditi), Feb–Apr 2025 dates. These dates are after IEX's 2024 data-center move, so IEX **outbound** delay is negligible and only the **350µs inbound** delay applies.
- Days: tune on 3 in-sample days, report on 2 out-of-sample days. Same parameters for every latency in the sweep.
- Trade 09:30:30–15:59:00 New York time only. Skip while either venue is halted or the NASDAQ book is crossed/locked.

## 3. Signal

On every NASDAQ best bid/offer update (time `t0`, NASDAQ tick timestamp):

| Side | Condition | Edge per share |
|---|---|---|
| Buy on IEX | IEX best ask `A_iex` ≤ NASDAQ best bid `B_nsdq` − `N` ticks | `B_nsdq − A_iex` |
| Sell on IEX | IEX best bid `B_iex` ≥ NASDAQ best ask `A_nsdq` + `N` ticks | `B_iex − A_nsdq` |

- `N` (minimum edge in cents) is the main tuning parameter. Grid: 1, 2, 3, 4.
- Fee check: round trip ≈ IEX take $0.0030 + NASDAQ take $0.0030 + SEC Section 31 on the sell leg (27.80 per million of notional ≈ $0.016 at $580) ≈ **2.2¢/share** (`config/fees.yaml`). So with base fees we expect **N ≥ 3** is needed; N = 1–2 shows the zero-fee picture.
- One signal per side per `t0`; ignore new signals on a side while an order on that side is in flight.

## 4. Orders

1. **IEX leg**: at `t0 + L + 350µs` (simulated arrival at IEX's book, see §5) send an **IOC limit** at the stale price (`A_iex` to buy, `B_iex` to sell), size `min(IEX displayed size at that price, 100 shares)`. Re-check nothing at send time: the whole point is that the book may have changed while we were "in flight".
2. **NASDAQ hedge**: on each IEX fill, immediately send an **IOC limit** for the filled quantity on the opposite side on NASDAQ at the current NASDAQ best price, arriving at `t_fill + L`. Allow the limit to be up to 1 tick worse than the signal price.
3. **Unhedged leftovers** (hedge missed): retry the hedge as IOC at the then-best NASDAQ price every 1 ms for up to 100 ms, then flatten at the NASDAQ best price however bad. Count these separately (§7).
4. **Limits**: max |position| 500 shares; flat at 15:59:00. Tag every order with its `signal_id` and leg (`IEX`/`HEDGE`/`FLATTEN`).

## 5. Latency

- `L` = our one-way reaction latency, from the NASDAQ update to our order arriving at IEX's speed-bump entry (and from an IEX fill to the hedge arriving at NASDAQ).
- Strategy Studio's `latencyToExchange` is in integer **milliseconds** (confirmed 2026-11-28) (`docs/vm_environment.md`), so it cannot express 350µs. Keep the simulator latency at **0** and delay sends **inside the strategy** with timers, like group_01's `VenueArbPlusLatencyStrategy` (`latency_ns`):
  - IEX leg: schedule the send at `t0 + L + 350µs`.
  - Hedge / flatten: schedule at event time + `L`.
- Sweep grid for `L` (µs): **0, 25, 50, 100, 200, 350, 500, 1000, 2000**, then refine around the cliff. Note that small `L` values are below the physical one-way latency between NASDAQ's and IEX's data centers; we still run them and mark the physical floor on the chart.
- Unit check done (Qunbo, 2026-11-28): `-latency_to_exchange 1` → entry to fill exactly 1 ms. For the sweep, give each run a name with its L (or one folder per L); `evaluate_backtest.py --latency-map` accepts run ids or folder names.

## 6. What to export per run (for `scripts/evaluate_backtest.py`)

- One run per (`L`, `N`, day) with the strategy name encoding them, e.g. `SQT_L0350_N3`.
- CRA exports: `export_cra_file` → `_fill.csv`, `_order.csv`, `_pnl.csv` (all three).
- `sweep.csv` with columns `run,latency_us` mapping each run name to `L`.
- A small signal log from the strategy (CSV): `signal_id, t0, side, nasdaq_px, iex_px, iex_size, edge_ticks, send_time`. This lets us count signals that never filled and check them against the order-fate research (which ones were D-Limit-repriced away).

## 7. How we evaluate (Yiqi)

Per run, with our venue fees (not Strategy Studio's flat fee): net PnL, PnL per share, number of signals, IEX fill rate (filled / sent), hedge slippage, unhedged/flatten PnL separately, max drawdown. Main outputs: **fill rate vs `L`** (share of signals whose stale IEX quote is still there on arrival; fee-free, so it isolates speed) and **net PnL vs `L`** for each fee scenario (`base`, `iex_tier2`, `no_sec31`, `zero`). Two cliff numbers (`src/research/cliffs.py`): **L_50**, where net PnL halves vs. the smallest `L`, and **L_0**, where it reaches zero; none if the strategy does not pay at the smallest `L`. `no_sec31` matters for SPY: at ~$580 the Section 31 fee (~1.6¢ per round trip) is larger than both exchange fees together and went to $0 on 2025-05-14, so it should not decide our answer about speed. N = 3¢ may produce few trades in 3–5 days; look at N = 1–2¢ under `no_sec31` and the fill-rate curve too. Report in-sample and out-of-sample separately.

## 8. Not in v1 (possible v2)

Exit on IEX instead of hedging on NASDAQ; size above 100 shares or walking multiple levels; using other venues as signal; predicting D-Limit repricing; any market making.

## Open questions for Qunbo

1. Can a single strategy instance subscribe to both IEX and NASDAQ depth and route orders to each market center?
2. Do Strategy Studio timers have µs resolution in backtests?
3. Does the fill simulator match an IEX IOC against the historical book at the simulated arrival time, including partial fills?
