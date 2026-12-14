# Zero-signal root cause audit — SPLED 3.6.5

## Root causes verified in 3.6.4 source

1. **ATR filter too restrictive:** 15m ATR had a hard 0.80% minimum. Many active USDT-M perpetuals never reach 0.80% 15m ATR, especially outside high-volatility bursts.
2. **Over-constrained timeframe alignment:** exact 15m + 1h + 4h direction match was mandatory. A neutral or weak counter-reading 4h frame removed otherwise aligned intraday setups.
3. **BTC was a global kill-switch:** `MIXED` and `UNKNOWN` BTC regimes rejected every candidate, even when the coin's own 15m/1h trend and trigger aligned.
4. **MACD had to accelerate:** histogram had to keep the same sign and retain at least 70% of the prior absolute value. Valid continuations with decelerating momentum were rejected.
5. **Structure/volume/trigger stacked as hard gates:** full HH+HL/LL+LH plus RSI/VWAP/volume and a strict breakout/reclaim candle created a very narrow intersection.
6. **Balanced order books were rejected:** `weightedImbalance * direction < 0.025` vetoed neutral books. A balanced book is not inherently bearish for a LONG or bullish for a SHORT.
7. **CVD threshold too high:** an absolute delta ratio of 0.08 was mandatory even when taker flow was neutral rather than opposed.
8. **Non-directional context became hard vetoes:** unavailable OI/funding context and `mixed liquidation flow` could reject otherwise valid candidates.
9. **Diagnostics hid the culprit:** technical analysis returned only null; scanner mapped every technical failure to one generic reason.

## Changes in 3.6.5

- 15m ATR floor 0.45%; completed 5m impulse range >= 0.50% remains mandatory.
- 15m + 1h alignment remains mandatory; only strong opposite 4h ADX >= 26 is a veto.
- Only confirmed opposite BTC BULL/BEAR regime vetoes; mixed/unknown/sideways get score penalties.
- MACD sign continuity instead of a strict 70% acceleration requirement.
- RSI and relative-volume thresholds widened modestly; partial confirmed structure is kept at reduced score; VWAP becomes a bounded context band.
- Order-book pressure and CVD veto only when materially against the side; balanced order books are eligible.
- Missing OI/funding data and mixed liquidation prints are context; material opposing funding/liquidation still vetoes.
- Every initial candidate rejection now has a named reason.
- The final market-depth/CVD validation stage checks up to twenty ranked technical candidates and returns at most ten; rejecting the first handful no longer prevents later viable candidates from being checked.

## Local validation completed

- Kotlin compilation of `TechnicalConfluenceEngine.kt` and `ProfessionalMarketIntelligence.kt` succeeded.
- Synthetic upward trend returned LONG with 15m/1h/4h alignment 3.
- Same trend with neutral 4h context returned LONG with alignment 2.
- BTC UNKNOWN no longer globally blocks coin-aligned setups.
- Sequence-advanced balanced order book permits both directions; materially opposing pressure remains a veto.

## Not claimed

No real-market backtest, live phone test, or accuracy percentage is claimed here. GitHub Actions Android unit tests/build and APK checksum still must pass for this version.