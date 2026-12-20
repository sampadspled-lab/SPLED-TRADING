# SPLED V2.9 ATR>=1.0 confirmed-entry replay

- Period: August-November 2026 UTC; July warm-up.
- Filters: ATR 1.00-5.00%; volume ratio >=1.50; LONG RSI 52-68; SHORT RSI 32-48; votes >=5/6.
- Entry: one completed 15m directional confirmation candle; body/range >=0.45; close in outer 30% of range; max 0.30% drift; enter at confirmation close.
- Exit: fixed 1.20% SL, fixed 0.70% target; 60-minute max hold after entry; no 15m/30m exit checkpoint.
- Costs: 0.075% round-trip fee and 0.05% adverse slippage per side.

## Counts

- Scanner signals before final quality filter: 130661
- Top-7 quality-filter candidates: 35951
- Accepted confirmed entries after confirmation and cooldown: 60
- Confirmation/cooldown rejections: 35891

## Overall result

| Metric | Trades | Rate |
|---|---:|---:|
| Target hit first (0.70%) | 26 | 43.33% |
| SL hit first (incl. same-bar ambiguous) | 15 | 25.0% |
| +0.30% touched before SL | 43 | 71.67% |
| Neither target nor SL within 60m | 19 | 31.67% |
| Mean net/trade | — | -0.2573% |
| Profit factor | — | 0.495 |

## Train vs November holdout

| Cohort | Trades | Target first | SL first | +0.30% before SL | Mean net | PF |
|---|---:|---:|---:|---:|---:|---:|
| Aug-Oct train | 44 | 40.91% | 31.82% | 72.73% | -0.3227% | 0.425 |
| November holdout | 16 | 50.0% | 6.25% | 68.75% | -0.0776% | 0.788 |

## LONG / SHORT

| Side | Trades | Target first | SL first | +0.30% before SL |
|---|---:|---:|---:|---:|
| LONG | 20 | 35.0% | 30.0% | 65.0% |
| SHORT | 40 | 47.5% | 22.5% | 75.0% |

## Monthly

| Month | Trades | Target first | SL first | +0.30% before SL |
|---|---:|---:|---:|---:|
| 2026-08 | 11 | 18.18% | 63.64% | 45.45% |
| 2026-09 | 18 | 61.11% | 22.22% | 94.44% |
| 2026-10 | 15 | 33.33% | 20.0% | 66.67% |
| 2026-11 | 16 | 50.0% | 6.25% | 68.75% |

## Entry rejection reasons

- ENTRY_TOO_EXTENDED: 26740
- INSUFFICIENT_FUTURE_BARS: 11
- NO_BEARISH_CLOSE_CONFIRMATION: 3422
- NO_BULLISH_CLOSE_CONFIRMATION: 5718

## Limitations

- Entry is at the confirmation candle close; the next four complete 15m candles are the 60-minute outcome window.
- No exit or interim scoring checkpoint at 15 or 30 minutes.
- Same-bar target/SL ambiguity is counted as SL-first; a same-bar +0.30% touch is not counted as preceding SL.
- OHLC replay cannot prove intrabar order or actual order-book fills.
- No five-position portfolio, funding, liquidation, market impact or correlation simulation.
- November-end universe selection introduces survivorship/selection bias.
- Net metrics include the stated fee and slippage assumptions; they do not guarantee live profitability.
