# SPLED TRADING research migration index

Official account/repository: sampadspled-lab/SPLED-TRADING
Research branch: research/v29-rootcause-4period
Base: audit/2.9.15-historical-backtest
Date: 2026-12-19

## Purpose
Centralize verified V2.9.0 research references previously created under sampadpadhi777-cmd, without copying unrelated repositories or modifying the new account's main branch.

## Migrated references
- archive/v2.9.0/SPLED_TRADING_V2_9_0_UNITTEST_FIXED_SOURCE.zip — verified V2.9.0 source archive.
- research/v2.9.0/scripts/ — replay scripts and V2.9.0 helper scripts.
- research/v2.9.0/reports/ — compact accuracy, blind-decision, micro-segment, next-open and no-SL reports.
- research/v2.9.0/scripts/backtest_v29_usdm_rootcause_4period.py — corrected +0.30%-before-SL and structural-geometry diagnostic script.
- research/v2.9.0/workflows/v29-rootcause-4period.yml — isolated workflow reference.

## Key run references
- Legacy run-461 baseline: https://github.com/sampadpadhi777-cmd/SPLED-TRADING/actions/runs/49177851166
- New-account 2.9.15 1,000-trade replay: https://github.com/sampadspled-lab/SPLED-TRADING/actions/runs/50032629173
- New-account 2.9.15 validation/build run: https://github.com/sampadspled-lab/SPLED-TRADING/actions/runs/50032629246
- Original V2.9.0 micro-segment replay: https://github.com/sampadpadhi777-cmd/SPLED-TRADING/actions/runs/50486299504
- Old-account follow-up job (failed before runner allocation): https://github.com/sampadpadhi777-cmd/SPLED-TRADING/actions/runs/50490114916

## Deliberate exclusions
- No unrelated repository/file cleanup.
- No deletion or modification of the old account.
- No changes to new-account main or existing production branches.
- No APK promotion or live strategy patch.
- Large generated trade CSVs were not copied in this first migration; scripts and compact summaries are preserved so they can be regenerated.
