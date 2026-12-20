# SPLED V2.9 Entry Intelligence V2 — Pullback/Reclaim

- Binance USD-M Futures USDT perpetuals; August-November 2026 UTC; July warm-up.
- Entry: completed 1h/4h trend + ADX/DMI + prior 20-bar breakout + low-volume retest/reclaim.
- Fixed exits: SL 1.20%, target 0.50%, max hold 60 minutes. Costs: 0.075% round-trip fee + 0.05% adverse slippage each side.

## Overall result

| Metric | Trades | Rate |
|---|---:|---:|
| Total accepted entries | 5 | — |
| Target hit first (0.50%) | 4 | 80.0% |
| SL hit first (1.20%) | 0 | 0.0% |
| +0.30% before SL | 0 | 0.0% |
| Time exit at 60m | 1 | 20.0% |
| Mean net/trade | — | 0.1669% |
| Profit factor | — | 2.24 |
| Adverse-first at ±0.20% | — | 60.0% |

## Train vs November holdout

| Cohort | Trades | Target first | SL first | +0.30 before SL | Time exit | Mean net | PF |
|---|---:|---:|---:|---:|---:|---:|---:|
| Aug-Oct train | 3 | 66.67% | 0.0% | 0.0% | 33.33% | 0.0274% | 1.122 |
| November holdout | 2 | 100.0% | 0.0% | 0.0% | 0.0% | 0.376% | None |

## LONG / SHORT

| Side | Trades | Target first | SL first | +0.30 before SL | Mean net | PF |
|---|---:|---:|---:|---:|---:|---:|
| LONG | 1 | 100.0% | 0.0% | 0.0% | 0.3746% | None |
| SHORT | 4 | 75.0% | 0.0% | 0.0% | 0.1149% | 1.684 |

## Monthly

| Month | Trades | Target first | SL first | +0.30 before SL | Mean net | PF |
|---|---:|---:|---:|---:|---:|---:|
| 2026-08 | 1 | 100.0% | 0.0% | 0.0% | 0.3775% | None |
| 2026-09 | 1 | 0.0% | 0.0% | 0.0% | -0.6726% | 0.0 |
| 2026-10 | 1 | 100.0% | 0.0% | 0.0% | 0.3775% | None |
| 2026-11 | 2 | 100.0% | 0.0% | 0.0% | 0.376% | None |

## Entry rejection reasons

- NO_RETEST_RECLAIM_WITHIN_45M: 600
- PULLBACK_VOLUME_NOT_CONTRACTING: 101

## Decision

**NO TRADE / NOT READY** — November holdout does not clear positive mean net and PF > 1.0.

## Limitations

- Historical OHLC replay cannot guarantee a live entry will not move against the trade.
- Same-candle ordering is unknowable from 15m OHLC; conservative SL-first is used.
- November-end symbol selection introduces survivorship/selection bias.
- Funding, liquidation, market impact, five-slot allocation and correlation are not simulated.
