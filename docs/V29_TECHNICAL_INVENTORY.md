# V2.9.0 technical inventory — SPLED USDⓈ-M Futures port

Reference source: `sampadpadhi777-cmd/SPLED-TRADING`, commit `bf9448a758094e09f00c55f53673e6d0c2fef206`, workflow run `46113030311` (workflow title: **SPLED TRADING V2.9.0 Android APK**).

This inventory separates what was actually implemented from what was not present. The source is Spot-origin code; the target branch ports public market-data transport and contract eligibility to Binance USDⓈ-M perpetuals.

## Actual technical signal logic

- **Market universe:** active USDT-quoted instruments; exclude stablecoin-like base assets and leveraged-token suffixes. Original source required Spot trading eligibility; Futures port uses `contractType == PERPETUAL` and retains trading-status/USDT filters.
- **Liquidity gate:** 24-hour quote volume at least `1,000,000 USDT`.
- **Discovery ranking:** `abs(24h priceChangePercent) * 0.70 + ln(1 + quoteVolume) * 0.30`. Keep top 500 for discovery, deeply analyse top 250, return top 7 scored signals.
- **Timeframes:** 15-minute, 1-hour and 4-hour OHLCV. Signal analysis requests 120 x 15m, 70 x 1h and 70 x 4h candles.
- **EMA trend:** EMA 9 versus EMA 21 on all three timeframes. The 15m values use the latest 60 closes; 1h and 4h use the latest 50 closes.
- **MACD:** EMA(12) minus EMA(26); signal is EMA(9) of the MACD series. Bullish when line is above signal; bearish when below.
- **RSI:** 14-period RSI. Long vote range 48–72; short vote range 28–52. It is used as a vote condition, not as a standalone entry trigger.
- **Divergence proxy:** compare latest 20 prices with the previous 20. Bullish when the latest 20-period price low is lower while average RSI is higher; bearish is the inverse using highs and lower average RSI.
- **ATR:** 14-period true range, where each true range is max(high-low, abs(high-previousClose), abs(low-previousClose)). ATR percentage is ATR divided by last price times 100.
- **Relative volume:** latest 15m candle volume divided by the average volume of the previous 20 candles (current candle excluded).
- **Final run's activity filters:** volume ratio must be at least 1.50x; ATR% must be in 0.80%–4.50%.
- **BTC regime:** BTC 1h EMA9/EMA21. Bull if EMA9 exceeds EMA21 by 0.1%; bear if below by 0.1%; otherwise sideways. Counter-trend signals receive a 7-point ranking penalty, not a hard rejection.
- **Six-vote consensus:** LONG votes = 15m EMA bull, 1h EMA bull, 4h EMA bull, MACD bull, RSI-in-range or bullish divergence, and 24h change > -4%. SHORT votes = the bearish equivalents and 24h change < +4%. Require at least 4 votes and a 2-vote lead over the opposite side.
- **Technical score:** 48 + 6 per directional vote; add up to 8 for relative volume above 0.8x; add up to 5 for ATR% above 0.25%; cap at 99. Signals below 55 are rejected. Since the vote gate already requires 4 votes (base score 72), the 55-point rejection threshold is effectively redundant for valid vote-qualified signals.
- **Target and stop planning:** target is ±0.70% from reference price. Stop distance is `clamp(ATR% * 1.35, 0.60%, 1.50%)`. The stop price is a planning/invalidation level; in the original PaperEngine it is not executed as a hard stop.
- **Original live-signal upgrade patch:** pullback entry = reference price ± 0.35 ATR (below for long, above for short); confirmation = pullback entry ± 0.12 ATR in the trade direction; 15m working range = reference price ± 1 ATR. UI states to reassess after the next closed 15m candle. These are calculated/displayed levels, not a real-time breakout/retest confirmation gate.

## Market-data and app plumbing

- Binance public REST data for exchange info, 24h tickers, klines and ticker prices.
- Futures port changes REST host/routes to `fapi.binance.com` family and the combined ticker stream to `wss://fstream.binance.com`.
- Futures price fetch reads the USD-M ticker-price list and filters the tracked symbols locally.
- Combined per-symbol `@ticker` WebSocket stream tracks up to 250 symbols; app has connection-state and stale-data/reconnect handling.
- Discovery scan is separate from tick updates: ticker streaming refreshes display prices, while deep technical analysis is periodic rather than recalculated on every tick.
- Chart UI exposes 1m, 5m, 15m, 1h, 4h and 1d views.
- Local paper state/history is persisted on-device; manual paper close and P&L summaries are present.

## Original paper engine and costs

- Up to 7 simultaneous paper slots; fixed notional sizing in the original engine.
- Entry/exit marking applies fee and slippage assumptions. The Futures port sets paper fee to 0.075% per side and computes collateral as notional divided by selected leverage.
- The original engine has no active hard stop (`stopHit = false`), no enforced per-trade/aggregate/daily loss cap and no finite time stop (`MAX_HOLD_MS = Long.MAX_VALUE`). A position can remain open indefinitely while losing.
- The source uses a placeholder USDT-to-INR conversion value of 1.0; INR-denominated display/P&L is therefore not a trustworthy currency conversion.
- The trailing exit only becomes eligible after +0.70% favourable movement; it closes on a 0.25% pullback from peak only when estimated net P&L is positive. A profit-protection exit is also conditional on net P&L remaining positive.

## Backtest included in the source — important limitation

The in-app backtest requests 1,000 x 15m candles but uses a simplified EMA9/EMA21 + RSI rule, not the full six-vote signal engine. It closes on +0.70% favourable movement or an opposite signal and subtracts a fixed 0.25% cost assumption. It does not validate the complete scanner/entry/exit strategy and must not be presented as a measured win rate for the live signal engine.

## Not implemented in the reference run

No ADX/DMI, VWAP, OBV, Bollinger Bands, Stochastic, CCI, Supertrend, order-book imbalance/depth, taker buy/sell flow, funding-rate filter, open-interest divergence, liquidation clusters, CVD, whale tracking, cross-coin correlation engine or market-wide squeeze detector were present in this V2.9 source. These must not be described as inherited features.

The source includes an optional ML loading/prediction hook, but the workflow archive had no trained model asset; it reported the model as missing. The active ranking in that build therefore used the technical score without an ML adjustment. No trained ML model is part of this port.

## Build scope

This port preserves the above implemented V2.9 calculations and signal-upgrade fields while moving public market data from Spot to USDⓈ-M perpetual endpoints. A successful APK build proves compilation and packaging; it does not establish profitability, target-touch accuracy, or safe live execution. The reference app's live mode was read-only and did not send exchange orders.
