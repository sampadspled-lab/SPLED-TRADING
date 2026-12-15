# SPLED TRADING 3.6.7 — Next-5m USDⓈ-M Futures Signal Engine

The existing SPLED TRADING Android app (`com.spledtrading.app`) is upgraded in place. Version code: 34.

## Decision horizon and signal logic

- Primary decision timeframe: **5-minute closed candles**. The engine uses EMA 9/21/50 and Wilder DMI/ADX for the primary directional bias.
- The completed 5m impulse trigger accepts a directional candle with at least **0.40% high-low range**, a directional body/close location, and a no-chase check.
- RSI is redesigned for short-horizon timing: 5m RSI(7), 5m RSI(14), RSI(7) slope and optional 15m RSI(14) context. Fast RSI is never treated as a standalone buy/sell signal. Paired exhaustion and strong opposing momentum guards reduce late or counter-direction entries.
- The optional 15m context, 1h/4h trend and BTC 5m/15m/1h regime are used as context/safety checks, not duplicate primary direction gates. Strong opposition remains a protective veto.
- The next-5m target boundary is estimated from the recent 8-bar median and 30-bar 80th-percentile 5m true range. The actual target is capped by the nearer opposing 5m swing/liquidity level.
- Structural stop-loss is derived from 5m swing structure and 5m ATR. The fee/slippage/spread-aware planner still requires at least **0.40% net reward** and **1.30 net reward/risk**.

## Intelligence retained

- 5m MACD, relative volume, VWAP, confirmed swing structure, liquidity sweeps and sequence-verified order-book context.
- Optional order-book data affects ranking only; missing book data does not erase a technically valid candidate.
- Funding, OI, CVD and liquidation feeds are not allowed to slow or block the next-5m scanner without validated incremental accuracy evidence.
- Scanner discovery still ranks eligible USDⓈ-M USDT perpetual contracts by 24h activity/liquidity, deeply analyses up to 250 candidates, validates up to 20 ranked candidates with fresh executable quotes and publishes at most 10.

## Execution and risk

- Manual live execution only; live exchange order placement is not implemented.
- Paper trading and position sizing protections are retained. Maximum holding policy remains 15 minutes; the analytical target horizon is the next 5-minute bar.
- Spread <=0.08%, final entry drift <=0.10%, signal age <=300 seconds, immutable scan-time entry/target/stop, structural stop and net reward/risk checks remain mandatory.
- No ML/model training is used. Confluence scores are ranking scores, not calibrated probabilities or proven win rates.

## Validation

Unit tests cover RSI fast/base behaviour, the 0.40% 5m trigger, optional context, strong-opposition protection, next-5m range estimation and fee-aware target planning. Android CI verifies tests and builds the APK. Synthetic regression tests do not establish live-market accuracy; out-of-sample replay and device/network testing are still required.
