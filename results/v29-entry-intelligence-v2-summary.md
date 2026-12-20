# SPLED V2.9 Entry Intelligence V2 — Pullback/Reclaim

- Binance USD-M Futures USDT perpetuals; August-November 2026 UTC; July warm-up.
- Entry: completed 1h/4h trend + ADX/DMI + prior 20-bar breakout + low-volume retest/reclaim.
- Fixed exits: SL 1.20%, target 0.30%, max hold 60 minutes. Costs: 0.075% round-trip fee + 0.05% adverse slippage each side.

## Overall result

| Metric | Trades | Rate |
|---|---:|---:|
| Total accepted entries | 9314 | — |
| Target hit first (0.50%) | 6146 | 65.99% |
| SL hit first (1.20%) | 1872 | 20.1% |
| +0.30% before SL | 6146 | 65.99% |
| Time exit at 60m | 1296 | 13.91% |
| Mean net/trade | — | -0.2245% |
| Profit factor | — | 0.341 |
| Adverse-first at ±0.20% | — | 40.86% |

## Train vs November holdout

| Cohort | Trades | Target first | SL first | +0.30 before SL | Time exit | Mean net | PF |
|---|---:|---:|---:|---:|---:|---:|---:|
| Aug-Oct train | 6836 | 65.74% | 20.79% | 65.74% | 13.47% | -0.2324% | 0.332 |
| November holdout | 2478 | 66.67% | 18.2% | 66.67% | 15.13% | -0.2026% | 0.367 |

## LONG / SHORT

| Side | Trades | Target first | SL first | +0.30 before SL | Mean net | PF |
|---|---:|---:|---:|---:|---:|---:|
| LONG | 4279 | 64.85% | 23.72% | 64.85% | -0.2653% | 0.3 |
| SHORT | 5035 | 66.95% | 17.02% | 66.95% | -0.1898% | 0.384 |

## Monthly

| Month | Trades | Target first | SL first | +0.30 before SL | Mean net | PF |
|---|---:|---:|---:|---:|---:|---:|
| 2026-08 | 2139 | 64.56% | 23.09% | 64.56% | -0.2599% | 0.303 |
| 2026-09 | 2189 | 66.06% | 21.01% | 66.06% | -0.2322% | 0.333 |
| 2026-10 | 2508 | 66.47% | 18.62% | 66.47% | -0.209% | 0.359 |
| 2026-11 | 2478 | 66.67% | 18.2% | 66.67% | -0.2026% | 0.367 |

## Entry rejection reasons

- 60M_SYMBOL_COOLDOWN: 1217
- ENTRY_TOO_EXTENDED: 65467
- INSUFFICIENT_POST_ENTRY_BARS: 11
- NO_TWO_BAR_PRICE_CONFIRMATION: 7143
- STRUCTURE_INVALIDATED: 32898

## Decision

**NO TRADE / NOT READY** — November holdout does not clear positive mean net and PF > 1.0.

## Limitations

- Historical OHLC replay cannot guarantee a live entry will not move against the trade.
- Same-candle ordering is unknowable from 15m OHLC; conservative SL-first is used.
- November-end symbol selection introduces survivorship/selection bias.
- Funding, liquidation, market impact, five-slot allocation and correlation are not simulated.
