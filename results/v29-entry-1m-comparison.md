# SPLED V2.9 — Matched 1m Entry Comparison

Matched cohort from the 5m-confirmed V2.9 replay. Control enters at the first 1m open after the 15m signal closes. Alternative inspects up to five completed 1m candles for a held retest/reclaim or continuation, then fills at the next 1m open.

- Matched V2.9 accepted signals: 8112
- Executable next-1m-open entries: 8112
- One-minute-confirmed entries: 6388

## Overall

| Entry method | Trades | Gross +0.30 touch | +0.30 before SL | SL first | Time exit | Mean net | PF |
|---|---:|---:|---:|---:|---:|---:|---:|
| Next 1m open | 8112 | 86.6% | 84.6% | 6.73% | 8.67% | 0.0164% | 1.124 |
| 1m confirmation | 6388 | 79.76% | 78.02% | 9.96% | 12.02% | -0.0556% | 0.711 |

## Train Aug-Oct versus November holdout

| Cohort / method | Trades | Gross touch | +0.30 before SL | SL first | Mean net | PF |
|---|---:|---:|---:|---:|---:|---:|
| train_aug_oct / Next 1m open | 5995 | 86.29% | 84.27% | 7.01% | 0.0122% | 1.09 |
| train_aug_oct / 1m confirmation | 4729 | 79.45% | 77.56% | 10.17% | -0.0596% | 0.696 |
| holdout_nov / Next 1m open | 2117 | 87.48% | 85.55% | 5.95% | 0.0284% | 1.233 |
| holdout_nov / 1m confirmation | 1659 | 80.65% | 79.32% | 9.34% | -0.0443% | 0.759 |

## One-minute confirmation stop sweep

| Stop | Trades | Target first | SL first | Mean net | PF |
|---:|---:|---:|---:|---:|---:|
| SL_0.45 | 6388 | 60.77% | 37.88% | -0.1133% | 0.485 |
| SL_0.60 | 6388 | 68.58% | 28.37% | -0.0929% | 0.565 |
| SL_0.75 | 6388 | 73.22% | 21.46% | -0.0771% | 0.625 |
| SL_0.90 | 6388 | 75.72% | 16.55% | -0.0669% | 0.665 |
| SL_1.20 | 6388 | 78.02% | 9.96% | -0.0556% | 0.711 |
| SL_1.50 | 6388 | 78.96% | 6.2% | -0.0512% | 0.73 |
| SL_1.80 | 6388 | 79.46% | 3.88% | -0.0473% | 0.747 |

## 1m confirmation rejection counts

- NO_1M_PRICE_CONFIRMATION: 1724

## Caveats

- The 1m study is run on the same signal cohort that passed the prior 5m confirmation, so it compares entry methods conditionally rather than recalculating the full scanner universe.
- Gross 0.30% touch ignores stop sequencing and is not a win rate; SL-aware target-first is reported separately.
- 1m OHLC cannot resolve order inside a minute; same-minute TP/SL collisions are counted SL-first.
- Universe selection by November-end quote volume retains survivorship/look-ahead bias.
- Funding, liquidation, portfolio concurrency, cross-coin correlation and market impact are not simulated.