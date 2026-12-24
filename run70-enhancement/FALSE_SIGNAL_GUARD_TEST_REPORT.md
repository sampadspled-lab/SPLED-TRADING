# SPLED V2.9.0 USD-M #70 — False-Signal Guard (test only)

Baseline: exact #70 source lineage `a6f69d039630103f0b447090674a305ca7ea4c56`.
Historical replay: workflow `51228766390`, artifact `17620248652`.
Period: 17 Sep–16 Dec 2026 UTC; 168h forward horizon; fixed 1.50% SL; 50,226 completed outcomes from 50,832 rows.

## Guard v1
- ATR (15m) > 2.0%
- Volume ratio > 5.0x
- Directional RSI exhaustion: LONG > 80, SHORT < 20
- BTC 1h regime opposes the trade
- Score 0=LOW, 1=WATCH, 2+=HIGH. HIGH stays visible, with reasons, but is excluded from the test PaperEngine entry selection.

## Exploratory holdout slice
| Cohort | N | +0.30% before SL | +0.70% target first | SL-first | Ambiguous |
|---|---:|---:|---:|---:|---:|
| All | 9,930 | 71.25% | 62.22% | 23.02% | 14.76% |
| 0 flags | 4,726 | 80.55% | 69.91% | 24.84% | 5.25% |
| 1 flag | 3,410 | 69.09% | 59.47% | 24.31% | 16.22% |
| 2+ flags (HIGH) | 1,794 | 50.84% | 47.16% | 15.77% | 37.07% |
| Eligible 0–1 | 8,136 | 75.75% | 65.54% | 24.62% | 9.85% |

## Interpretation
HIGH flags identify weak forward follow-through and materially more same-candle ambiguity. They do **not** identify only SL-first outcomes: the 2+ flag cohort has lower SL-first, mainly because ambiguity is much higher. Eligible 0–1 retains 81.9% of signals and improves +0.30% touch-before-SL and target-first rates, but SL-first is 24.62% versus baseline 23.02%. So this version is **not proven to reduce conditional SL hits**.

The rules were selected after exploratory inspection of the full saved dataset. The final chronological 20% slice was inspected during selection; it is not blind validation. Use the result as hypothesis generation only, then validate on a future unseen period. Repeated snapshots are not independent trades. Same-candle 15m ordering is ambiguous. No fees/slippage/funding or actual paper execution is modelled.

The saved ledger does not include wick/body/close-location, failed 20-bar swing break and reclaim, retest/follow-through, 1m intrabar path, or open-interest/funding changes. A true fake-breakout detector needs those timestamp-aligned features and should only block after testing whether they lower SL-first on unseen data. No APK was built; full Android Gradle build/unit tests were not run.
