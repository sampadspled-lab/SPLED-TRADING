# SPLED V2.9 — Causal Adaptive Entry / Exit Research

The V2.9 top-ranked scanner candidates are recorded at signal close, before any later 5m confirmation. Immediate entry is the next 1m open. The alternative waits for a completed 1m retest/reclaim or continuation and enters at the following 1m open. Adaptive candidates have no fixed percentage stop or take-profit. Initial invalidation is the recent 1m swing plus an ATR-derived buffer; trailing/momentum variants exit on changed market structure. The existing 60m horizon is only a maximum time cap. +0.30% is a diagnostic, never an exit condition.

- Raw causal scanner candidates: 116050
- Checksum-verified daily archives: 31515/31517

## Entry methods

| Method | Candidates | Executed after cooldown | Fixed control mean net | Fixed control PF |
|---|---:|---:|---:|---:|
| NEXT_1M_OPEN | 116042 | 4164 | -0.1498% | 0.461 |
| ONE_MINUTE_CONFIRM | 116042 | 1410 | -0.1649% | 0.431 |

## Adaptive experiment variants

| Entry / Exit | Train trades | Train mean net | Train PF | Nov trades | Nov mean net | Nov PF |
|---|---:|---:|---:|---:|---:|---:|
| NEXT_1M_OPEN__STRUCTURE_10_STATIC | 50 | -0.5063% | 0.321 | 4112 | -0.1763% | 0.688 |
| NEXT_1M_OPEN__STRUCTURE_20_STATIC | 50 | -0.1297% | 0.818 | 4114 | -0.1616% | 0.739 |
| NEXT_1M_OPEN__STRUCTURE_30_STATIC | 50 | -0.247% | 0.702 | 4114 | -0.1408% | 0.78 |
| NEXT_1M_OPEN__STRUCTURE_20_BUFFER_0.10_ATR | 50 | -0.1078% | 0.843 | 4114 | -0.1472% | 0.754 |
| NEXT_1M_OPEN__STRUCTURE_20_BUFFER_0.40_ATR | 50 | -0.1603% | 0.784 | 4114 | -0.1618% | 0.744 |
| NEXT_1M_OPEN__CHAND_20_ATR_2.0 | 50 | -0.4316% | 0.16 | 4114 | -0.1902% | 0.466 |
| NEXT_1M_OPEN__CHAND_20_ATR_2.5 | 50 | -0.4496% | 0.172 | 4114 | -0.1936% | 0.505 |
| NEXT_1M_OPEN__CHAND_20_ATR_3.0 | 50 | -0.3777% | 0.336 | 4114 | -0.1911% | 0.552 |
| NEXT_1M_OPEN__PIVOT_TRAIL_20 | 50 | -0.2519% | 0.565 | 4114 | -0.1978% | 0.551 |
| NEXT_1M_OPEN__EMA_REVERSAL_20 | 50 | -0.3189% | 0.545 | 4114 | -0.1942% | 0.596 |
| NEXT_1M_OPEN__PIVOT_PLUS_EMA_20 | 50 | -0.4502% | 0.281 | 4114 | -0.2074% | 0.508 |
| ONE_MINUTE_CONFIRM__STRUCTURE_10_STATIC | 22 | -0.2707% | 0.63 | 1388 | -0.2262% | 0.6 |
| ONE_MINUTE_CONFIRM__STRUCTURE_20_STATIC | 22 | -0.1416% | 0.836 | 1388 | -0.2093% | 0.666 |
| ONE_MINUTE_CONFIRM__STRUCTURE_30_STATIC | 22 | -0.221% | 0.766 | 1388 | -0.2072% | 0.681 |
| ONE_MINUTE_CONFIRM__STRUCTURE_20_BUFFER_0.10_ATR | 22 | -0.3577% | 0.669 | 1388 | -0.1984% | 0.677 |
| ONE_MINUTE_CONFIRM__STRUCTURE_20_BUFFER_0.40_ATR | 22 | -0.0736% | 0.908 | 1388 | -0.2106% | 0.668 |
| ONE_MINUTE_CONFIRM__CHAND_20_ATR_2.0 | 22 | -0.5251% | 0.113 | 1388 | -0.1614% | 0.502 |
| ONE_MINUTE_CONFIRM__CHAND_20_ATR_2.5 | 22 | -0.4528% | 0.2 | 1388 | -0.1862% | 0.495 |
| ONE_MINUTE_CONFIRM__CHAND_20_ATR_3.0 | 22 | -0.4749% | 0.275 | 1388 | -0.2068% | 0.494 |
| ONE_MINUTE_CONFIRM__PIVOT_TRAIL_20 | 22 | -0.2799% | 0.611 | 1388 | -0.1988% | 0.543 |
| ONE_MINUTE_CONFIRM__EMA_REVERSAL_20 | 22 | -0.3598% | 0.52 | 1388 | -0.2273% | 0.543 |
| ONE_MINUTE_CONFIRM__PIVOT_PLUS_EMA_20 | 22 | -0.4954% | 0.344 | 1388 | -0.2134% | 0.493 |

## Selected using Aug-Oct only: None

## Locked November holdout decision: NO_TRADE_NOT_VALIDATED

## Caveats

- November is chronological for these exact entry/exit candidates, but it has been viewed in prior V2.9 research; it is not a never-viewed market period.
- OHLC bars cannot reveal the exact path inside a minute. Stops are checked conservatively; EMA exit signals execute at the next 1m open.
- Raw candidates are the existing scanner top-seven after signal-time technical ranking; this test is causal but still conditional on the V2.9 scanner and November-end universe.
- Funding, liquidation, spread changes, order-book depth, impact, portfolio slot limits and correlation are not simulated.
- Historical paper-replay results do not guarantee live fills. Main/V2.9 production engine and APK remain untouched.
