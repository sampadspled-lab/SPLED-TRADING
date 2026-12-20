# SPLED TRADING V2.9.0 — USD-M Futures

Android paper-trading signal scanner built from the original V2.9 technical foundation.

## Market and signal engine

- USDⓈ-M USDT perpetual contracts only.
- Original V2.9 15m technical decision framework with 1h/4h trend context, EMA alignment, RSI, MACD, ATR, relative volume, six directional votes and BTC regime adjustment.
- Indicators, volume and structural pivots use only exchange-confirmed closed candles.
- A fresh per-symbol public ticker quote is used for the one market-style paper entry; a setup is discarded if its structural stop/target is no longer on the correct side of entry.
- One entry per symbol, immutable structural stop-loss and take-profit; no staged entry.

## Risk and execution

- Stop-loss from the latest confirmed 15m swing with an ATR buffer; target from the nearest opposing confirmed 15m swing or ATR projection fallback.
- Paper manager enforces the frozen stop and target; planned stop-risk includes modeled exit slippage and round-trip fees.
- Up to 7 simultaneous paper positions. $50,000 virtual notional per slot in this research build.
- Public USD-M market data only. Live exchange order placement and private account execution are not implemented.

## Validation

- Android JUnit tests and debug APK build are run by the V2.9 USD-M build workflow.
- Historical replay uses official Binance USD-M monthly klines, point-in-time 24h liquidity ranking, 15m OHLC and a chronological holdout. OHLC cannot reveal exact intrabar order when both exit levels fall inside one candle.
- Ranking scores are heuristic, not calibrated win probabilities. No profitability guarantee is made.
