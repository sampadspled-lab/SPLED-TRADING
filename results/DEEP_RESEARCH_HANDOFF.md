# SPLED V2.9.0 Deep Research — New Account Handoff

Date: 2026-12-19
Repository: `sampadspled-lab/SPLED-TRADING`
Branch: `research/v29-deep-rootcause-2026`
Scope: isolated research only. No changes to `main`, V3.6.7 production source, APK, or live execution behaviour.

## Why this branch exists

The earlier V2.9.0 replay work was carried out under the separate GitHub account `sampadpadhi777-cmd`. The new research is now being continued in `sampadspled-lab`, which already contains the newer V3.6.7 app. To avoid overwriting that app, this branch is based on the new account's current `main` and contains only research scripts, research reports, and the exact V2.9.0 source fixture.

## Migrated inputs

- Exact source fixture: `research-fixtures/SPLED_TRADING_V2_9_0_UNITTEST_FIXED_SOURCE.zip`
- Replay script: `.github/scripts/backtest_v29_usdm_rootcause_4period.py`
- Source-only preparation scripts: `upgrade_live_signals.py`, `port_usdm.py`
- Prior micro-segment results and consolidated root-cause report under `results/`
- Workflow: `.github/workflows/v29-rootcause-4period.yml`

The fixture was transferred as a Git blob using base64 and verified as a ZIP in the new research workflow. The research runner no longer needs to download the fixture from the old account.

## Previously observed evidence (not yet independently rerun in this account)

### +0.30% before SL — keep the definition exact

| Experiment | +0.30% before SL | Key caveat |
|---|---:|---|
| Original ATR invalidation, 56,060 signals | 25.90% | Same-bar events treated conservatively |
| Fixed 1.20% stop, 56,060 signals | 62.53% | 17.82% same-bar ambiguous |
| No-SL favourable touch | 72.05% in 15m; 79.29% in 30m | Not before-SL and not net win rate |
| Dynamic micro-segment | 65–70% was before first exit, **not before SL** | Corrected metric is separate in root-cause replay |

Do not combine these values: they use different stop definitions, horizons, and event ordering.

### Dynamic structural segment

Selected segment: ATR 2.0–3.0%, volume ratio 1.5–2.0x, RSI 30–40.

- Discovery Jan-Feb: 156 trades, mean net +0.2972%, PF 1.441.
- Validation Mar-Apr: 157 trades, mean net -0.3588%, PF 0.676.
- May/July were negative; September/November were only marginally positive.
- Average structural target distance was about 2.6–2.8%; average stop distance about 4.0–4.5%; average reward/risk below 1.
- Decision: NOT VALIDATED. No promotion to APK or live trading.

## Root-cause hypotheses that need measured confirmation

1. **Entry adverse excursion:** the earlier narrow stop/target grid had roughly 69–71% stop-first results. This suggests poor timing or weak direction quality, not only bad exits.
2. **Distance/horizon mismatch:** multi-timeframe structural pivots can select far 4h levels even when maximum holding is 60 minutes.
3. **Target reachability:** structural target may be too far relative to realized movement in the holding window.
4. **Repeated/correlated signals:** per-symbol cooldown is not a full five-position portfolio simulation.
5. **Data leakage / survivorship:** the previous universe was selected using November-end volume and archive availability.
6. **Fill realism:** next 15m open is only a bar proxy; OHLC cannot establish intrabar event order.
7. **Cost uncertainty:** previous model used 0.05% adverse slippage and 0.10% fee per side, excluding funding and impact.
8. **ML availability:** reviewed V2.9.0 source package lacked `ml_model.json`; the packaged app therefore did not have a verified active ML inference path.

## Research sequence

1. Re-run the migrated baseline on the new account and verify all input checksums, counts, and report generation.
2. Preserve the exact V2.9.0 scanner and separate entry-quality analysis from exit-geometry analysis.
3. Measure MAE/MFE, +0.30% touch at 15/30/60 minutes, +0.30% strictly before SL, target-first, stop-first, same-bar ambiguity, time exits, and net PnL separately.
4. Report stop and target distance distributions (P10/P25/median/P75/P90), target/stop source counts, reward/risk distribution, and outcomes by side, score, vote, ATR, volume, RSI and BTC regime.
5. Compare geometry no-trade gates using only decision-time data; never move structural stops to artificial levels. If the nearest valid stop is too far, reject or wait for a better entry.
6. Test entry variants independently: next-open, pullback/retest, and confirmation entry. Use identical costs and untouched validation periods.
7. Replace the November-end universe shortcut with point-in-time universe construction in a subsequent replay before making a final robustness claim.
8. Run a true portfolio replay with concurrency, capital, position sizing, funding and liquidation constraints before any live-readiness claim.

## Decision gate

No strategy variant is approved unless corrected +0.30%-before-SL measurement, net expectancy and profit factor are positive across chronological validation and all four untouched test windows, with realistic costs and a point-in-time universe. A gross +0.30% touch rate alone is not sufficient.

## Current workflow status

The first new-account attempt exposed a 404 because the fixture was referenced using the wrong raw URL. The fixture has now been migrated into this branch and the workflow updated to use the local copy. The current run is the first attempt with all required inputs local to the new repository; wait for its completed logs before treating the replay as executed.
