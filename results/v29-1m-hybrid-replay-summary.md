# SPLED V2.9 — 1m confirmation precision replay

- Period: 2026-09-01 00:00 to 2026-11-30 23:59 UTC (91 calendar days)
- Universe: 250 complete symbols; selected 250 before test window
- Original 15m + 1h + 4h deterministic scanner preserved; test changes only execution confirmation and replay granularity.
- Costs: 0.075% fee per side + 0.050% slippage per side.
- Stop/target are structure-based; invalid setups are rejected, never forced into the configured bounds.

## Overall comparison

| Cohort | Trades | Target first | SL first | Same-1m ambiguous | +0.3% 15m | +0.3% 30m | +0.3% 60m | +0.3% before exit | Net-positive | Mean net/trade | PF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline_15m_signal_next_1m_open | 27299 | 38.82% | 22.79% | 0.09% | 62.97% | 72.4% | 79.6% | 73.55% | 48.31% | -0.2748% | 0.616 |
| hybrid_all_confirmed | 5374 | 51.0% | 46.72% | 0.37% | 70.79% | 78.27% | 83.64% | 54.54% | 52.08% | -0.292% | 0.449 |
| hybrid_high_confidence | 3087 | 45.74% | 51.05% | 0.23% | 71.17% | 78.78% | 84.03% | 59.73% | 47.23% | -0.2778% | 0.513 |
| hybrid_false_break_reclaim | 15 | 80.0% | 20.0% | 0.0% | 86.67% | 86.67% | 86.67% | 73.33% | 80.0% | 0.2041% | 2.084 |
| hybrid_continuation_break | 3073 | 45.59% | 51.19% | 0.23% | 71.1% | 78.75% | 84.02% | 59.68% | 47.09% | -0.28% | 0.511 |

## Monthly holdout slices

| Month | Cohort | Trades | Target first | SL first | +0.3% 15m | +0.3% 30m | +0.3% 60m | Mean net/trade | PF |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 2026-09 | baseline_15m_signal_next_1m_open | 10366 | 38.79% | 22.64% | 62.28% | 71.44% | 78.89% | -0.327% | 0.564 |
| 2026-09 | hybrid_all_confirmed | 2038 | 51.08% | 46.57% | 71.1% | 77.82% | 82.97% | -0.2773% | 0.467 |
| 2026-09 | hybrid_high_confidence | 1212 | 44.47% | 52.48% | 71.29% | 77.81% | 82.92% | -0.2731% | 0.519 |
| 2026-10 | baseline_15m_signal_next_1m_open | 8394 | 38.92% | 21.85% | 63.0% | 72.62% | 79.74% | -0.2333% | 0.66 |
| 2026-10 | hybrid_all_confirmed | 1726 | 50.52% | 46.99% | 69.7% | 78.39% | 84.01% | -0.3211% | 0.405 |
| 2026-10 | hybrid_high_confidence | 1002 | 46.11% | 50.5% | 70.06% | 79.14% | 84.13% | -0.2958% | 0.488 |
| 2026-11 | baseline_15m_signal_next_1m_open | 8539 | 38.75% | 23.89% | 63.79% | 73.36% | 80.34% | -0.2524% | 0.641 |
| 2026-11 | hybrid_all_confirmed | 1610 | 51.43% | 46.65% | 71.55% | 78.7% | 84.1% | -0.2793% | 0.474 |
| 2026-11 | hybrid_high_confidence | 873 | 47.08% | 49.71% | 72.28% | 79.73% | 85.45% | -0.2636% | 0.534 |

## Decision gate

- 400-trade minimum: PASS (3087 post-cooldown high-confidence trades at score >= 75).
- This is a research-only result. Do not promote the new entry/target layer unless independent month slices are positive, the confidence bands improve monotonically, and the 400-trade gate is met.

## Interpretation and limitations

- 1m OHLC resolves ordering across different minutes, but cannot prove the order of high/low events within the same 1m candle; same-minute target/stop is stop-first.
- Historical 1-second ticker/trade path is not reconstructed from 1m candles. The live app must use WebSocket ticks for live exits; this replay validates 1m entry confirmation and 1m stop/target path only.
- Funding, liquidation, market impact and portfolio-level five-slot concurrency are excluded; fee and slippage assumptions are explicit model inputs.
- The universe uses current Data Vision symbol folders and August 2026 liquidity ranking; delisted contracts unavailable in the archive listing may be excluded.
- The 15m strategy is the V2.9 deterministic scanner; high-confidence entry/target intelligence is a research variant and is not yet promoted into the APK.
- The 0-100 confidence score is a deterministic confluence score, not a statistically calibrated target-hit probability or guarantee; confidence bands must be checked on untouched windows.
- A high gross +0.30% excursion rate is not equivalent to a net winning trade.
- Trades are skipped if any minute is missing between signal and confirmation or in the 60-minute replay window.
- Stop gaps are filled at the adverse 1m open; target gaps use the target limit conservatively. Intraminute sequence remains unknown.
- Removing the stop-distance cap can lower stop-hit frequency while increasing the loss size when a stop is hit; compare stop distance and net expectancy, not SL-first alone.