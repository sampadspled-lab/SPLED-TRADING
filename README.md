# SPLED TRADING 2.9.1 — USDⓈ-M Futures

Android paper-trading and market-intelligence app using Binance USDⓈ-M USDT-margined perpetual contract market data. REAL mode is read-only: no exchange credentials or live orders are implemented.

## Run-461 technical signal engine
- Baseline: successful GitHub Actions run 46113030311.
- The run-461 EMA, RSI/divergence, MACD, multi-timeframe votes, 1.50x volume gate, 0.80–4.50% ATR gate, score weights, BTC regime penalty, direction decision and target/pullback formulas are preserved.
- Technical candle inputs now come from Binance USDⓈ-M perpetual contracts (15m, 1h, 4h), not Spot.
- Contract eligibility requires status TRADING, contractType PERPETUAL, quoteAsset USDT and marginAsset USDT.
- Signal reference entry remains fixed; live contract last price is stored separately and must pass the freshness/drift/plan checks before paper entry.

## Futures-specific market context
- Contract last-price ticker is distinct from Futures mark price.
- Mark price is used for paper position valuation and protective-stop monitoring.
- Mark/index premium, current funding rate and next funding time are shown.
- 15m open-interest change and taker buy/sell ratio are displayed as context only. They do not change score or direction until validated against Futures historical outcomes.

## Futures ML policy
- Spot-trained model files are rejected.
- CI attempts to train a new 90-day USDⓈ-M Futures model from closed 15m Futures candles, with a chronological holdout.
- Model class confidence is not a probability of profit.
- If training fails or holdout balanced accuracy is below 40%, ML is disabled and the original technical ranking runs without ML contribution.

## Paper simulation and known limits
- Maximum five simultaneous virtual positions; USD 50,000 notional cap per position.
- Existing paper risk ceilings: 0.5% per-position and 2% aggregate open risk against the simulated wallet.
- Protective stop monitoring uses Futures mark price; hybrid profit-protection exits remain.
- Funding is displayed but is not yet charged in paper P&L.
- No leverage/margin-tier or liquidation engine is simulated. Paper fills, fees and slippage remain approximations.
- No live order placement, API key storage or exchange account trading.
- The app has not been device/network tested here. CI success does not establish higher directional accuracy or live execution quality.

## Validation needed
Before relying on the new market source, compare the same frozen run-461 logic over a cost-aware, out-of-sample USDⓈ-M Futures walk-forward test and forward paper trades. Do not interpret the 0–99 ranking score or ML confidence as a guaranteed win probability.
