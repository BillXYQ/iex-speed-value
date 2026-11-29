# Final Report Outline

Owner of the outline: Yiqi (Yiqi Xu). Each section lists who writes it, what it draws on, and its status.
Status: ✅ material ready · 🟡 code ready, waiting for data · ⬜ not started.

## 1. Introduction (Yiqi) ⬜
- Latency arbitrage on fragmented markets; IEX's answer: the 350µs speed bump plus the Signal / D-Limit.
- Research question and Q1–Q4 (`docs/PROJECT_PLAN.md` §1). One-paragraph preview of findings.

## 2. Background (Yiqi) ✅
- IEX speed bump by period (CLAUDE.md table; sources in plan §2).
- Quote instability (crumbling quote) and D-Limit mechanics: adjustment to 1 tick beyond the unstable level, new timestamp, 2 ms determinations, 10 ms opt-in reprice/cancel (`docs/dlimit_identification.md` §2–3).
- D-Limit approval (2020), launch 2020-10-01, Citadel Securities v. SEC (D.C. Cir. 2022).
- Fees and the 2.2¢/share round-trip hurdle (`docs/fees.md`, `config/fees.yaml`).

## 3. Related work (Yiqi) ✅ draft below

## 4. Data (Aditi, Yiqi) 🟡
- Sources, dates, in-/out-of-sample split; parsers (Aditi's repo); shared format (`docs/data_format.md`).
- Validation: course-parser cross-check on IEX DEEP 2022-08-01 (818,336/818,336 snapshot matches); DEEP+ checks once data arrive.
- Data access problems and what we did (`docs/data_contingency.md`). Clock comparability between IEX and NASDAQ.
- Descriptive IEX facts from Stage 1 (`results/iex_bbo_20220801/`): wide own spread, ~20% of best prices last < 350µs.

## 5. Methodology
- 5.1 Events and response lags (Yiqi) 🟡: `src/research/quote_lags.py`.
- 5.2 Order fates and who moved the quote (Yiqi) 🟡: `src/research/order_fates.py`, `docs/dlimit_identification.md` §4–5, sensitivity switches.
- 5.3 Strategy (Qunbo, Yiqi) 🟡: `docs/strategy_spec.md`.
- 5.4 Latency sweep and evaluation (Qunbo, Yiqi) 🟡: Strategy Studio runs + `scripts/evaluate_backtest.py`; Python cross-check `src/research/backtest.py`; cliff definition; in-sample tuning, out-of-sample reporting.

## 6. Results
| Question | Figure / table | Produced by | Status |
|---|---|---|---|
| Q1 response lag | lag histogram with 350µs line; quantiles (all vs. crossed) | `scripts/quote_lags.py` | 🟡 |
| Q2 reprice vs. cancel | fast/slow attribution table; label counts; sensitivity table | `scripts/quote_lags.py`, `scripts/order_fates.py` | 🟡 |
| Q3 stale-quote fates | end reasons of exposed orders; sniped share | `scripts/order_fates.py`, `quote_lags` `crossed` + `execute` | 🟡 |
| Q4 latency cliff | net PnL vs. L per N and fee scenario; Strategy Studio vs. Python | `scripts/evaluate_backtest.py`, `scripts/py_latency_sweep.py` | 🟡 |
| Q5 (stretch) D-Limit before/after | fast-response share 2020 Q3 vs. Q4 | `quote_lags` on TAQ quotes | ⬜ needs data |

## 7. Evolution of the research (all) ✅ running
From `docs/iteration_log.md`: what changed, why, and the result, in order.

## 8. Limitations (Yiqi) ✅ list
- Cross-venue lags rely on exchange clocks agreeing; same-ns ties are flagged.
- Top-of-book simulation without market impact; NBBO built from IEX + NASDAQ only.
- D-Limit attribution is inferred from fingerprints, not labelled by IEX; users can mimic the pattern.
- Strategy Studio latency is in whole ms (confirmed), so sub-ms latency is simulated inside the strategy.
- "Faster than 350µs" is an upper bound on IEX-initiated repricing: customers can react to earlier signals elsewhere (ES, Arca, Cboe). Placebo timing table reported alongside.
- SPY's high price makes the Section 31 fee dominate the round-trip cost in our window; results are shown with and without it.
- Not yet checked, so not cited: Hasbrouck (1995), Hasbrouck and Saar (2013), Menkveld and Zoican (2017) were suggested by a reviewer; verify before adding. The physical NASDAQ–IEX one-way latency floor also needs a source before it goes on a chart.
- ~5 trading days, one symbol.

## 9. Conclusion (Yiqi, Qunbo) ⬜

## 10. Team contributions and how to reproduce (all) ⬜
Contributions per member; commands from the three repos' READMEs.

---

## Related work (draft)

**Latency arbitrage and its cost.**
- Budish, Cramton and Shim (2015), "The High-Frequency Trading Arms Race: Frequent Batch Auctions as a Market Design Response," *QJE* 130(4), 1547–1621. Continuous limit order books create mechanical arbitrage from stale quotes; uses ES and SPY. Our strategy is a cross-venue version of that sniping.
- Aquilina, Budish and O'Neill (2022), "Quantifying the High-Frequency Trading 'Arms Race'," *QJE* 137(1), 493–564. LSE message data: races are frequent and the modal race is decided in 5–10 µs. Motivates why a 350µs delay matters.
- Shkilko and Sokolov (2020), "Every Cloud Has a Silver Lining: Fast Trading, Microwave Connectivity, and Trading Costs," *JF* 75(6), 2899–2927. When weather removes the fastest traders' edge, adverse selection and trading costs fall.

- Bartlett and McCrary (2019), "How Rigged Are Stock Markets? Evidence from Microsecond Timestamps," *Journal of Financial Markets* 45, 37–60. SIP vs. direct-feed latencies (~1.1 ms for quotes) and how little is gained from them; supports our clock/latency discussion.
- Baldauf and Mollner (2020), "High-Frequency Trading and Market Performance," *JF* 75(3), 1495–1526. Theory: faster sniping lowers information production; delaying all orders except cancellations restores the trade-off, which is the logic of a speed bump.

**Speed bumps and IEX.**
- Hu (2019), "Intentional Access Delays, Market Quality, and Price Discovery: Evidence from IEX Becoming an Exchange," SEC DERA / SSRN 3195001. Trading costs and adverse selection fall after IEX's speed bump gets a protected quote.
- Brolley and Cimon (2020), "Order-Flow Segmentation, Liquidity, and Price Discovery: The Role of Latency Delays," *JFQA* 55(8), 2555–2587. Theory: a delay improves liquidity at the delayed venue but moves informed flow elsewhere.
- Chen, Foley, Goldstein and Ruf (2017), "The Value of a Millisecond: Harnessing Information in Fast, Fragmented Markets," SSRN 2860359.

- Aldrich and Friedman (2023), "Order Protection Through Delayed Messaging," *Management Science* 69(2), 774–790. Model (plus lab evidence) of how a messaging delay protects pegged orders, at the cost of longer queues.

**The crumbling quote signal and D-Limit.**
- Bishop (2017), "The Evolution of the Crumbling Quote Signal," IEX white paper. Origins and performance of the signal behind D-Limit.
- Veryzhenko and Pataillot (2025), "The Humble Crumble: What Predictive Analytics Can Tell Us About The Market," HAL hal-05090282. Tracks how versions of IEX's crumbling quote indicator evolved.
- SEC approval of D-Limit (Release 34-89686, 85 FR, 2020-09-01) and Citadel Securities LLC v. SEC, 45 F.4th 27 (D.C. Cir. 2022), which upheld it.

**Our contribution relative to these:** an order-level look (DEEP+) at *who* removes stale IEX quotes after NASDAQ moves, and how that sets the latency at which sniping stops paying after fees.
