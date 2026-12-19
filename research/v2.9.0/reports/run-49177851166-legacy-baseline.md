# Legacy run-461 technical baseline — run 49177851166

Origin: sampadpadhi777-cmd/SPLED-TRADING, branch spled/real-money-readiness.
Workflow: https://github.com/sampadpadhi777-cmd/SPLED-TRADING/actions/runs/49177851166
Date: 2026-12-13. This is separate from the later V2.9.0 USD-M 15m/60m and 2.9.15 3m replays.

## Test definition
- 60-day historical replay, 30 Binance USD-M symbols.
- 15m signal snapshots, 1m execution path.
- Target +0.70% within 15 minutes.
- Stop = ATR(14) × 1.35, clamped to 0.60%–1.50%.
- Maximum entry drift 0.20%; app-style top-7 cross-sectional ranking.
- Technical-only baseline; no trained ML model.
- Later period is chronological but not a completely virgin holdout.

## Overall result

| Metric | Result |
|---|---:|
| Signals | 4,566 |
| Target hits | 1,621 (35.50%) |
| Stops | 511 (11.19%) |
| Ambiguous | 1 |
| Timeouts | 2,433 (53.29%) |
| Wilson 95% lower bound | 34.13% |
| Signal coverage | 2.89% |

By side:
- LONG: 423/1,355 targets = 31.22%; 157 stops; 775 timeouts.
- SHORT: 1,198/3,211 targets = 37.31%; 354 stops; 1,658 timeouts.

## Entry delay sensitivity

| Entry delay | Accepted signals | Target hits | Target precision |
|---|---:|---:|---:|
| 1 minute | 2,148 | 675 | 31.42% |
| 2 minutes | 1,617 | 480 | 29.68% |

The 1-minute delayed cohort rejected 2,418 signals for excessive drift (661 LONG, 1,757 SHORT); the 2-minute cohort rejected 2,949 (903 LONG, 2,046 SHORT). Later fill did not improve accuracy.

## Early adverse excursion — first ±0.10% event

This records which side was touched first in the first 1, 3 or 5 minutes. If both sides were touched within the same 1m bar, the result is ambiguous. MAE/MFE cover the whole early window.

| Window | Side | Adverse first | Favourable first | Same-bar ambiguous | No ±0.10% touch | Mean MAE | P90 MAE |
|---|---|---:|---:|---:|---:|---:|---:|
| 1m | LONG | 37.56% | 31.14% | 24.28% | 7.01% | 0.214% | 0.474% |
| 1m | SHORT | 31.77% | 34.44% | 29.87% | 3.92% | 0.199% | 0.459% |
| 3m | LONG | 41.03% | 33.58% | 25.09% | 0.30% | 0.355% | 0.778% |
| 3m | SHORT | 33.23% | 36.22% | 30.08% | 0.47% | 0.372% | 0.813% |
| 5m | LONG | 41.03% | 33.87% | 25.09% | 0.00% | 0.440% | 0.940% |
| 5m | SHORT | 33.39% | 36.44% | 30.08% | 0.09% | 0.466% | 1.027% |

Interpretation:
- LONG entries more often saw a 0.10% adverse move before a 0.10% favourable move, especially in the first 1–5 minutes.
- Same-bar ambiguity is substantial; OHLC cannot resolve tick order.
- Early MAE grows over 3–5 minutes. This is consistent with weak entry timing / early adverse excursion, but does not alone prove the direction was wrong.

## Selected later-period variants
- Baseline 4-of-6 both sides: development 506/1,719 = 29.44%; later period 1,115/2,847 = 39.16%.
- LONG-only 4-of-6: development 31.81%; later period 30.55%.
- SHORT-only 4-of-6: development 27.73%; later period 41.64%.
- Side-specific LONG positive-24h / SHORT strong-close: development 33.04%; later period 40.57%.
- 5-of-6 both sides: development 28.81%; later period 40.72%.
- Some restrictive variants had tiny samples (for example confirmed-not-chased LONG: 18 development and 15 later-period signals); their percentages are not robust.

## Root-cause clues and limitations
1. Entry timing: delayed entries fell to 31.42%/29.68% target precision; early adverse-first events were common.
2. Timeout: 53.29% did not reach target or stop within 15m.
3. Side asymmetry: SHORT outperformed LONG, particularly later; side-only variants still need independent validation.
4. Correlated vote design: 15m/1h/4h EMA and MACD are overlapping trend evidence. This is a hypothesis to test with feature ablation, not proven attribution.
5. The universe and later period are not a completely untouched holdout.
6. Target precision is not net expectancy; this replay does not prove positive P&L after actual costs.
