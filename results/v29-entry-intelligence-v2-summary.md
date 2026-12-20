# SPLED V2.9 Entry Micro-Confirmation V4 — 5m

- Binance USD-M Futures USDT perpetuals; August-November 2026 UTC; 15m scanner and 5m execution/exit candles.
- Entry: V2.9 15m signal + soft quality ranking + 5m retest/reclaim or momentum continuation; no 5m volume veto.
- Fixed exits: SL 1.20%, target 0.30%, max hold 60 minutes. Costs: 0.075% round-trip fee + 0.05% adverse slippage each side.

## Overall result

| Metric | Trades | Rate |
|---|---:|---:|
| Total accepted entries | 8112 | — |
| Target hit first (0.30%) | 5505 | 67.86% |
| SL hit first (1.20%) | 1413 | 17.42% |
| +0.30% before SL | 5505 | 67.86% |
| Time exit at 60m | 1194 | 14.72% |
| Mean net/trade | — | -0.1898% |
| Profit factor | — | 0.386 |
| Adverse-first at ±0.20% | — | 54.49% |

## Train vs November holdout

| Cohort | Trades | Target first | SL first | +0.30 before SL | Time exit | Mean net | PF |
|---|---:|---:|---:|---:|---:|---:|---:|
| Aug-Oct train | 5994 | 67.88% | 17.62% | 67.88% | 14.5% | -0.1911% | 0.384 |
| November holdout | 2118 | 67.8% | 16.86% | 67.8% | 15.34% | -0.1858% | 0.391 |

## LONG / SHORT

| Side | Trades | Target first | SL first | +0.30 before SL | Mean net | PF |
|---|---:|---:|---:|---:|---:|---:|
| LONG | 3773 | 68.62% | 19.29% | 68.62% | -0.2028% | 0.372 |
| SHORT | 4339 | 67.2% | 15.79% | 67.2% | -0.1784% | 0.399 |

## Monthly

| Month | Trades | Target first | SL first | +0.30 before SL | Mean net | PF |
|---|---:|---:|---:|---:|---:|---:|
| 2026-08 | 1887 | 67.41% | 18.07% | 67.41% | -0.1952% | 0.377 |
| 2026-09 | 1985 | 67.71% | 18.44% | 67.71% | -0.2024% | 0.37 |
| 2026-10 | 2122 | 68.47% | 16.45% | 68.47% | -0.1771% | 0.405 |
| 2026-11 | 2118 | 67.8% | 16.86% | 67.8% | -0.1858% | 0.391 |

## Entry rejection reasons

- 60M_SYMBOL_COOLDOWN: 702
- ENTRY_TOO_EXTENDED_5M: 69507
- INSUFFICIENT_POST_ENTRY_5M_BARS: 5
- NO_5M_ENTRY_CANDLE: 10
- NO_5M_PRICE_CONFIRMATION: 12221
- STRUCTURE_INVALIDATED_5M: 25493

## Decision

**NO TRADE / NOT READY** — November holdout does not clear positive mean net and PF > 1.0.

## Limitations

- Historical OHLC replay cannot guarantee a live entry will not move against the trade.
- Same-candle ordering is unknowable from 5m OHLC; conservative SL-first is used. MAE/MFE use only candles through the first exit event.
- November-end symbol selection introduces survivorship/selection bias.
- Funding, liquidation, market impact, five-slot allocation and correlation are not simulated.
