# SPLED USD-M short-term trading — solution blueprint (research only)

Date: 2026-12-19
Research scope: V2.9.0 USD-M signal lineage, optimized for intraday short-horizon trades.
Working horizon: 15m setup context, 5m/1m entry trigger, maximum 60m holding. The original V2.9.0 APK and production code remain untouched.

## Executive design decision

Do not try to make a 60-minute trade reach a 2.6–2.8% structural target while carrying a 4.0–4.5% stop. Those levels are not fit for the intended holding period. Do not solve this by clipping the structural stop to an arbitrary percentage; that falsifies invalidation. A setup whose genuine structural risk is too wide should be rejected or entered later at a better price.

The short-term design should be:
- 15m = context and setup.
- 5m = trigger and trade management.
- 1m = event ordering / fill-resolution replay where archive data allows.
- 60m hard maximum holding; test earlier time-stop behaviour.
- Structure sets invalidation; realized volatility and cost-aware feasibility decide whether the setup is eligible.
- The +0.30% gross favourable threshold is a separate metric from a net-profit target.

## Evidence-based problems already established

1. The structural micro-segment used average target distances 2.62–2.84%, average stops 4.05–4.46%, and average RR 0.773–0.851. Its discovery result (+0.2972% mean net, PF 1.441) failed validation (-0.3588%, PF 0.676) and was negative in May and July. Do not deploy it.
2. A separate narrow ATR-stop grid produced SL-first of 70.84% in training and 68.75% in November holdout; mean net -0.3382% and -0.3037%; PF 0.349 and 0.399. This indicates adverse entry ordering remains a major issue even when the stop is relatively close.
3. For the original V2.9.0 stop model, +0.30% before ATR SL was 25.90% on 56,060 signals. Fixed 1.20% SL produced 62.53%, but 17.82% of cases were same-bar ambiguous. These are different stop rules and must not be pooled.
4. No-SL +0.30% touch was 72.05% within 15m and 79.29% within 30m; these gross excursions do not establish stop survival or net profitability.
5. Earlier 65–70% micro-segment figure was +0.30% before first exit, not +0.30% before SL. Always report them as separate metrics.
6. The prior historical universe was selected using November-end volume / archive coverage, introducing survivorship/look-ahead bias. Next 15m open is a proxy, not an exchange fill. 15m OHLC cannot establish event order inside a candle.
7. Reviewed V2.9.0 PaperEngine did not enforce the displayed invalidation line. The backtest stop model and paper engine behaviour therefore did not match.
8. The reviewed V2.9.0 package had no ml_model.json asset; ML inference was not verified and scoring fell back to technical-only.

## Proposed short-term solution architecture

### 1. Split setup, trigger and execution into distinct gates

**15m setup**
- Preserve core EMA(9/21), RSI, MACD, ATR, volume, and BTC-regime concepts from V2.9.0.
- Use 15m direction as the main setup, not require all 15m/1h/4h indicators to agree perfectly.
- 1h is a weighted context / strong-opposition check; 4h is context only for a 60m trade.
- BTC BULL/BEAR strongly opposing the trade can penalize or veto; MIXED/UNKNOWN should not globally veto a coin-specific setup.
- Distinguish continuation from reversal. A low RSI alone is not a LONG signal; require evidence of reclaim / higher low / momentum turn. Same for high RSI SHORTs.

**5m trigger**
- Do not blindly enter at the 15m signal close.
- LONG: pullback toward a 5m EMA / prior breakout level, then a closed 5m reclaim or local higher-low + break of trigger candle high.
- SHORT: symmetric pullback/retest and bearish reclaim.
- If price never pulls back and extends, do not chase; mark the signal missed.
- Cancel if the trigger is stale, spread too wide, price drift exceeds guard, or the structural invalidation/target has already been crossed.
- Compare three entry families in replay: next-open baseline, pullback/retest, and continuation confirmation. Use only decision-time data.

**1m execution verification**
- Use 1m OHLC/trades only for precise first-touch sequencing and entry/exit resolution; do not let future 1m information affect the 5m/15m decision itself.
- Same 1m candle target/SL conflict remains ambiguous unless trades/tick data resolves it. Conservatively count stop-first.

### 2. Replace impossible geometry with eligibility gates, not fake stop clamps

At decision time:
- Find the nearest confirmed 5m/15m structural invalidation on the wrong side of the entry.
- Add a small volatility buffer (test 0.10–0.20 ATR, not assume optimal).
- Find the nearest opposing 5m/15m liquidity/swing level as the first target.
- A distant 4h pivot should not be selected for a 60m target/stop if a nearer executable intraday level exists. 1h/4h levels are context unless they are the nearest valid barrier.
- Reject the setup if no valid structural stop exists inside the predeclared risk budget; never move the stop artificially closer.
- Reject the setup if a realistic structural target cannot cover costs and the minimum net reward, or lies outside plausible movement for the next 60m.

Test geometry gates as separate, pre-registered variants:
- Structural stop distance caps: 0.60%, 0.80%, 1.00%, 1.20%, 1.50% (reject, never clamp).
- Net reward/risk floors: 1.00, 1.20, 1.30, 1.50 after costs.
- Target-feasibility: nearest structural target must be within a train-derived 60m movement quantile (e.g., 60th/70th/80th percentile) and have enough room after entry/exit costs.
- Buffer: compare 0.10, 0.15, 0.20 ATR.
Do not choose settings on validation or holdout windows.

### 3. Make +0.30% a measurable milestone and net target a separate exit

Report these separately:
1. +0.30% touched at any time in 15m / 30m / 60m.
2. +0.30% strictly before SL (same-candle touch and stop is ambiguous; conservative exclusion).
3. +0.30% before first exit (strictly before target/SL event).
4. Target-first, SL-first, same-bar ambiguous and time-exit.
5. Gross and net P&L after fees, slippage, spread and funding.

Cost-aware target math:
- The previous research model assumed 0.10% fee each side + 0.05% slippage each side = about 0.30% round-trip, before funding/impact.
- The user's latest stated fee assumption is 0.075% each side. At 0.05% slippage each side this is about 0.25% round-trip, before funding/impact.
- Do not hardcode one cost as fact. Replay both 0.075% and 0.10% per-side fee scenarios and at least 0.03%, 0.05%, 0.10% slippage per side.
- A gross +0.30% move is not a net +0.30% result. To bank +0.30% net, target gross movement has to exceed round-trip cost plus 0.30%, with extra room for funding/impact/spread.
- Use actual order-side spread and maker/taker assumptions when available.

### 4. Test a two-stage profit-protection exit

Candidate exit experiment only; not production-approved:
- At +0.30% gross favourable movement, test partial realization (e.g., 50% or 70%) versus full hold.
- For remaining size, move protection only to a cost-aware scratch/lock level after considering fees, slippage and spread; do not assume entry-price stop is net break-even.
- Compare no-trail, cost-aware scratch, and ATR/structure trail after the milestone.
- If no +0.10% favourable progress after two completed 15m candles, test an early time exit; otherwise allow up to 60m.
- Always test whether early partial exits improve net expectancy or simply cut winners. This must be out-of-sample.

### 5. Reduce false signals without making the scanner silent

- Use one primary directional engine (15m setup + 5m trigger). Avoid duplicate hard gates from RSI, MACD, EMA, ADX, structure and volume all measuring similar momentum.
- Keep data integrity as hard gates: closed candle, fresh quote, valid contract, executable spread, no crossed entry/stop/target, and signal expiry.
- Use 1h/4h/BTC mixed context as score/rank penalties; only strong opposite context is a veto.
- Treat order book, CVD, OI, funding and liquidation as optional ranking context unless their feed is fresh, synchronized and empirically shown to improve out-of-sample expectancy. Missing context is not bearish.
- Scores are rankings, not probabilities. Calibrate probabilities from forward outcomes by score bucket and report reliability/confidence intervals.
- Return a rejection reason for every candidate so zero-signal periods can be diagnosed.

### 6. Prevent overfitting and repair the research design

- Build the eligible USDT-M universe point-in-time at each signal timestamp using only historical tradable contracts and rolling liquidity; remove November-end universe selection.
- Keep discovery, validation, and untouched test windows chronological. Use at least several rolling walk-forward folds spanning different volatility/regime months.
- Pre-register a small number of hypotheses. Avoid scanning hundreds of feature combinations and selecting the lucky winner.
- Correct for repeated tests / multiple comparisons, report sample sizes and confidence intervals.
- Deduplicate overlapping per-symbol signals; run separate raw-signal and executable-entry cohorts.
- Simulate the actual maximum number of positions, capital, sizing, correlations, funding, liquidation and exchange constraints.
- Use 1m or trade-level data for path ordering; 15m-only same-bar ambiguity should never be silently resolved in favour of the strategy.

### 7. Reconcile app behaviour before any release

- The displayed SL must not be represented as enforced unless PaperEngine actually enforces it.
- Before any APK change, separately test paper stop trigger, gaps, fees, partial exits, trailing, time exit and app lifecycle/offline handling.
- Do not claim ML capability until a USD-M Futures model asset is actually trained, packaged and runtime-verified. For now treat model output as unavailable and run technical-only baseline.
- Do not change V2.9.0 APK or current main branch during research.

## Required experiment matrix

All variants use the same point-in-time market data, timestamps, fills and cost assumptions so comparisons are fair.

| Experiment | Change | Primary diagnostic |
|---|---|---|
| B0 | Reproduce current V2.9.0 baseline | exact reproducibility |
| E1 | 5m pullback/retest entry | MAE before +0.30, +0.30-before-SL |
| E2 | closed 5m continuation trigger | false-break rate / net expectancy |
| G1 | structural stop-distance rejection caps | survival vs opportunity loss |
| G2 | intraday-only structural pivots | target/SL distance & time-to-target |
| G3 | reward/risk + 60m target-feasibility | timeouts, net PF |
| X1 | no partial vs 50% vs 70% at +0.30 | net expectancy and runner contribution |
| X2 | cost-aware scratch vs structure trail | giveback and stop-out rate |
| X3 | 30m no-progress time stop vs 60m | expectancy and capital time efficiency |
| C1 | fee/slippage/funding sensitivity | robustness to costs |
| U1 | point-in-time universe | remove survivorship/look-ahead bias |
| P1 | full multi-position portfolio replay | portfolio expectancy, risk and drawdown |

## Approval gate

A setup is not approved just because it touches +0.30% often. Required:
- Positive net expectancy after realistic costs.
- Profit factor >1 across all untouched walk-forward test folds, not just one month.
- Adequate sample size and confidence interval; no dependence on one coin or one regime.
- +0.30%-before-SL reported with exact same-bar policy and enough observations.
- Target reachability inside the holding window and risk distance consistent with position-sizing constraints.
- Reproducible fill/stop/exit behaviour in PaperEngine and subsequent forward paper run.

Current decision: **research hypotheses only; no production or live-readiness claim.**
