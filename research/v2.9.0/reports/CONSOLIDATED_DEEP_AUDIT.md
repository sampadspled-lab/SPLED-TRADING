# SPLED TRADING — consolidated signal-quality and target-reachability audit

Date: 2026-12-19
Official destination: sampadspled-lab/SPLED-TRADING
Research branch: research/v29-rootcause-4period
Production boundary: isolated research only. No production branch, APK, live-order behaviour or current main strategy was modified.

## Executive decision

**The available evidence does not justify real-money confidence.** Multiple historical tests show that the engine can generate a direction, but the trade plan does not consistently produce a reachable, cost-positive exit. The most direct explanation for negative results is a poor payoff distribution: average net winner is much smaller than average net loser. A second direct problem is that the 2.9.15 replay did not enforce the user's 60-minute maximum holding time. A third is that many entries never achieved the minimum +0.30% favourable move.

Do not treat synthetic tests, APK build success, signal score, or target-touch percentage as live win-rate proof.

## 1. Cross-experiment evidence — definitions kept separate

### A. Legacy run-461 baseline (old-account run 49177851166)
- 60 days, 30 symbols, 15m signal snapshots, 1m execution path, +0.70% target, ATR stop 0.60–1.50%, 15m horizon.
- 4,566 signals; target hit 35.50%; stop 11.19%; timeout 53.29%.
- LONG target precision 31.22%; SHORT 37.31%.
- +1m entry delay: 2,148 accepted, 31.42% target precision. +2m: 1,617 accepted, 29.68%.
- First-minute ±0.10% adverse event came first for 37.56% of LONG and 31.77% of SHORT; same-bar ambiguous 24.28% and 29.87%.
This indicates frequent early adverse excursion and weak target reachability. It is separate from the V2.9.0 USD-M and 2.9.15 experiments.

### B. Original V2.9.0 USD-M ATR-invalidation replay
- 56,060 signals, Sep 1–Nov 30 2026.
- Target touched 67.76%; SL touched 47.71%.
- Target-first 53.88%; conservative SL-first 35.50%; 5,102 same-15m-bar ambiguous.
- Gross +0.30% touch within 60m: 84.71%.
- Gross +0.30% before ATR stop: 25.90%.
A gross touch at any time is not the same as a move before the stop.

### C. V2.9.0 fixed 1.20% stop replay
- Gross +0.30% before fixed SL: 62.53%.
- +0.30% and SL in the same 15m candle: 17.82% ambiguous.
- +0.30% only after SL: 4.36%; neither: 15.29%.
Not directly comparable with the ATR-stop replay because the stop definition changed.

### D. V2.9.0 stop-free excursion replay
- Gross +0.30% touch in 15m: 72.05%.
- Gross +0.30% touch in 30m: 79.29%.
These are favourable excursions with no stop ordering, not executable net wins.

### E. V2.9.0 narrow ATR target/stop optimization
- Sep–Oct training, 8,849 filtered trades: target hit 25.60%; SL-first 70.84%; net-positive 27.04%; mean net -0.3382%; PF 0.349.
- November holdout, 3,946 trades: target hit 27.80%; SL-first 68.75%; net-positive 29.42%; mean net -0.3037%; PF 0.399.
- Median stop distance ~0.46%; median target ~0.92%.
The best of 25 parameter combinations remained loss-making.

### F. V2.9.0 structural micro-segment four-period replay
Selected discovery segment: ATR 2.0–3.0%, volume ratio 1.5–2.0x, RSI 30–40.
- Discovery Jan–Feb: 156 trades, mean net +0.2972%, PF 1.441.
- Validation Mar–Apr: 157 trades, mean net -0.3588%, PF 0.676.
- May: 50 trades, mean net -0.5049%, PF 0.571.
- July: 112 trades, mean net -0.2513%, PF 0.741.
- September: 49 trades, mean net +0.1402%, PF 1.199.
- November: 132 trades, mean net +0.0436%, PF 1.050.
Validation failed; May and July lost. Average target distance was 2.62–2.84%, stop 4.05–4.46%, average reward/risk below 1. Not a production candidate.

Important correction: the old micro-segment report's 57.96–69.64% metric was +0.30% before first dynamic exit, not +0.30% before SL. A corrected before-SL metric was added to a follow-up script, but that GitHub Actions job failed before a runner was allocated. No new replay result exists for that corrected metric.

## 2. New-account 2.9.15 1,000-trade replay — strongest direct evidence

This experiment already exists on the new account:
- Run: https://github.com/sampadspled-lab/SPLED-TRADING/actions/runs/50032629173
- Branch: audit/2.9.15-historical-backtest
- Dataset: 45 days, Nov 2–Dec 16 2026, 60 USD-M symbols, 3m trade and mark-price candles, 1.28 million market rows.
- 1,000 accepted entries, 1,000 closed trades, five concurrent slots.
- Gross +0.30% is measured from actual entry fill to mark-price high/low before fees and exit slippage.

### Results

| Metric | Result |
|---|---:|
| Target hits | 521 / 1,000 = 52.10% |
| Stop-first misses | 479 / 1,000 = 47.90% |
| Gross +0.30% touch | 587 / 1,000 = 58.70% |
| Stop-first trades that touched +0.30% | 66 / 479 = 13.78% |
| Stop-first trades never touching +0.30% | 413 / 479 = 86.22% |
| Mean net return per trade | -0.2096% |
| Profit factor | 0.420 |
| Total test P&L | -₹104,802.35 |
| Average planned gross target | 0.4477% |
| Median holding time | 24 minutes |

Correct interpretation:
- **41.3% of trades never reached +0.30% before their stop.**
- Another **6.6% reached +0.30% but later reversed and hit SL** instead of the planned target.
- 52.1% reached the planned target.
So +0.30% was not impossible: it occurred in 58.7%, but 41.3% had no such favourable excursion.

### Why 52.1% target hits still lost money

Trade-level CSV analysis:
- Target winners: average gross +0.4418%, average net +0.2918% (about +₹145.90 on the test's ₹50,000 notional).
- Stop losers: average gross -0.6048%, average net -0.7550% (about -₹377.49).
- Average net loss is about 2.59 times the average net win.
- At that payout ratio, a win rate of about **72.12%** is required to break even. Actual target hit rate was 52.10%.
- LONG: target hit 50.32%, mean net -0.2301%, PF 0.381.
- SHORT: target hit 53.67%, mean net -0.1915%, PF 0.457.
Both sides lost; disabling only one side is not proven as a solution.

This payoff asymmetry is the clearest quantified cause of negative expectancy. The issue is not only accuracy; the average stop loss is much larger than the average net target win.

### Why some +0.30% touches still became losses

Of 479 stop-first trades:
- 66 had touched +0.30% earlier, but the engine had no +0.30% profit lock, partial exit or trailing-to-cost rule. They later closed at the structural stop.
- 413 never touched +0.30%; their mean maximum favourable excursion was only 0.0763%.
This identifies two separate fixes to test: better entry quality for the 413 that never moved favourably, and a tested profit-protection rule for the 66 that did.

The 66 touches are not automatically 66 executable winners. Touches used 3m mark-price highs/lows and a fixed spread proxy, not historical executable order-book fills.

## 3. Source-code root causes verified on the new 2.9.15 branch

### Root cause 1 — no 60-minute maximum holding enforcement
- Historical test policy explicitly says no time exit.
- PaperExitPolicy.closeReason has no elapsed-time parameter and closes only on stop or net target.
- Median holding 24m; 20.3% of trades stayed open longer than 60m; 6.7% longer than 120m; longest about 2,214m (36.9 hours).
This conflicts with a 60-minute maximum holding policy. A 60-minute capped replay is required before using these numbers for that strategy.

### Root cause 2 — reward/risk is not a hard eligibility gate
ShortTermMovementIntelligence calculates targetGrossPct / stopPct and uses it only as a score adjustment:
- RR >=1.0: +4 score.
- RR >=0.75: +1 score.
- RR below 0.75: -4 score.
There is no hard rejection requiring minimum net RR. A high directional vote count can still leave a low-RR plan above the replay's score >=60 entry threshold. The realised average winner/loss ratio confirms this is harmful.

### Root cause 3 — directional votes are not independent evidence
The six votes include EMA8/21, RSI7/slope, short momentum, MACD built from the same EMA8/21 pair, candle/breakout and VWAP. Several are correlated measurements of the same short-term trend/price movement. Four votes can look like four confirmations while representing fewer independent sources.

DMI and taker flow are not required to align; they mostly add score and only jointly veto a side when both are strongly opposed. This allows a plan with weak/neutral order-flow confirmation to qualify. This is a code-based risk hypothesis; the current trade CSV did not save per-trade feature values, so exact contribution to each false signal is not quantified yet.

### Root cause 4 — movement capacity is a heuristic, not a calibrated probability
The engine calculates grossCapacity as the maximum of ATR × 3.8, short-range × 1.10, and absolute momentum × 1.80, then sets a target from 65% of that capacity, capped at 0.70%.
One noisy/high value can dominate. It is not a calibrated probability that target will be reached before stop within a specified time. The 52.1% target hit and 58.7% +0.30 touch results show target feasibility is not calibrated.

### Root cause 5 — +0.30% is tracked, but not protected
The replay records hit03 and maximum favourable excursion. It does not move the stop, take a partial or close at +0.30%. The 66 stop trades that previously reached +0.30% later suffered full stop losses.

### Root cause 6 — entry quality remains weak
The 413/1,000 trades that never touched +0.30% indicate the engine often enters before a favourable impulse is established or in a market without enough follow-through. The current test does not record enough per-trade feature diagnostics to attribute each failure to RSI, DMI, taker flow, VWAP, breakout or BTC regime.

### Root cause 7 — backtest and production risk sizing differ
Historical test hardcodes ₹50,000 notional per position, ₹1,750 per-trade risk ceiling and ₹7,000 aggregate open risk. Production ManualRiskSizingPolicy in the same branch specifies ₹12,000 capital, max 5x leverage, ₹250 max risk per trade and ₹750 aggregate open risk.
This is a material model mismatch. Percentage expectancy and PF remain useful, but absolute INR P&L and risk utilisation are not a faithful replay of production sizing.

### Root cause 8 — historical market execution is approximate
- 3m mark-price high/low is used for target, stop and +0.30% touch; it is not executable trade-price path.
- Spread is a constant 0.05% proxy per symbol; historical bid/ask snapshots are absent.
- 3m OHLC cannot prove intrabar order; simultaneous target/stop is conservatively stop-first.
- Funding included where available, but December funding files were missing for all symbols. Funding P&L in sample was about -₹59, so not the main cause of -₹104,802.
- Universe ranking uses final-window 24h movement/range/turnover and has survivorship/look-ahead bias.
- Test stops after first 1,000 accepted entries and has five-slot skips; it is not a full point-in-time portfolio replay.

## 4. Current new-account engine status

Current main branch is SPLED 3.6.7, a different engine from the 2.9.15 3m replay:
- 5m primary direction with EMA9/21/50 and DMI.
- Completed 5m directional trigger with body/close-location and range checks.
- RSI7/14, MACD, relative volume, VWAP and confirmed structure as context/ranking.
- BTC regime only vetoes confirmed fully aligned opposing context; missing context is not fabricated.
- Target is nearer opposing 5m swing/liquidity level capped by next-5m range estimate.
- Stop uses protected 5m swing plus 0.15 ATR buffer; structural RR bounded by 2 ATR.
- Spread <=0.08%, entry drift <=0.10%, signal age <=300s.
- Costs deducted before minimum +0.40% net reward and net RR >=1.30 checks.
- Manual live execution only; no exchange order placement; max holding policy 15m.

The 3.6.5/3.6.6 audits fixed the earlier zero-signal issue: overly restrictive ATR, mandatory 4h alignment, BTC UNKNOWN/MIXED kill-switch, strict MACD acceleration, stacked structure/volume gates, balanced-orderbook rejection and unnecessary hard data dependencies were relaxed or made context-only.

**But the current 3.6.7 documents do not claim real-market accuracy.** Synthetic tests and successful Android CI prove code/build integrity, not live-market win rate or positive net expectancy. Do not assume the new engine solved false signals until it has its own point-in-time, execution-aware historical and forward replay.

## 5. Fixes to test — not production changes yet

1. Enforce the user's time horizon. Add explicit 60m time exit to 2.9.15 research replay (or the current engine's stated 15m horizon). Check target/stop on final eligible bar first; if neither hits, close at executable/mark close at the time limit. Report time exits separately.
2. Hard net-RR gate. Reject if structural stop risk makes net reward/risk too low after fees, spread and slippage. Test thresholds 1.0, 1.3 and 1.5 on discovery only, then freeze and validate. Do not merely subtract four score points.
3. Do not clamp structural stop and pretend it remains valid. If nearest valid invalidation is too far for risk budget, reject or wait for a better entry.
4. Calibrate target feasibility. Estimate probability of +0.30%, +0.40% and planned target being reached before structural stop within 5/15/30/60m, conditional on ATR regime, realised range, trend, direction, spread and time of day. Use walk-forward calibration, not max(ATR×3.8, range×1.1, momentum×1.8) as a probability proxy.
5. Test profit protection. Compare no protection vs partial take-profit at +0.30% vs moving stop to break-even plus costs after +0.30%. Use 1m mark/trade data; report net expectancy, PF, stop-out after touch and slippage.
6. Reduce correlated votes. Run one-feature ablations and grouped-feature tests. Require at least one independent directional confirmation (e.g. DMI/DI or taker flow) rather than counting EMA and MACD as independent evidence.
7. Entry timing confirmation. Test close-confirmed breakout/retest or pullback/reclaim entry against immediate next-open. Preserve immutable signal-time levels and reject stale/drifted entries. Measure adverse-first/favourable-first in 1/3/5m.
8. Point-in-time universe. Reconstruct eligible symbols using historical listings/liquidity at each timestamp, not end-window current rankings.
9. Execution realism. Use 1m (preferably tick/book) trade and mark prices, historical spread where available, realistic taker fees, funding and slippage. Report same-bar ambiguity.
10. Match production sizing. Use actual ManualRiskSizingPolicy limits and full five-slot portfolio replay with capital, notional, correlated exposure and aggregate risk.
11. Record per-signal diagnostics. Save RSI/slope, EMA spreads, MACD, ATR, RVOL, VWAP distance, DMI/ADX, taker ratio, candle body/close location, breakout, BTC regime, target/stop distances, net RR, entry drift, MAE/MFE, exit reason and time.
12. Pre-register validation. Use discovery, validation and at least four non-overlapping untouched test windows. Require positive net expectancy and PF >1 across every holdout, confidence intervals and forward paper confirmation.

## 6. Migration inventory and boundaries

Migrated into new-account branch research/v29-rootcause-4period:
- Verified V2.9.0 fixed-source archive at archive/v2.9.0/SPLED_TRADING_V2_9_0_UNITTEST_FIXED_SOURCE.zip.
- V2.9.0 replay scripts: accuracy, blind-decision, micro-segment, next-open, no-SL, plus helper port/upgrade scripts.
- Compact V2.9.0 accuracy, blind-decision, micro-segment, next-open and no-SL reports.
- Root-cause four-period script and workflow.
- This consolidated report and the legacy run-461 baseline report.

The branch is based on the new account's existing audit/2.9.15-historical-backtest branch. New-account main and unrelated repositories/files were not modified. Existing new-account branches and 2.9.15/3.6.7 work remain intact. Old account remains intact as an archive/reference; nothing was deleted or changed there.

Large generated trade CSVs were not copied in this first migration; corresponding scripts and compact summaries are preserved so they can be regenerated. This avoids bloating the active repository with duplicate raw outputs.

## Final gate

No current setup is approved for real-money confidence. The strongest evidence is negative net expectancy (PF 0.420 in the 2.9.15 1,000-trade replay), large stop losses relative to net target wins, a 41.3% failure rate to touch +0.30%, no 60m exit in that replay, and an uncalibrated target-capacity estimate. Next task is a 60m-capped replay with per-trade feature diagnostics and profit-protection / RR-gate variants, using the new account only. No APK or production strategy change until tests pass.
