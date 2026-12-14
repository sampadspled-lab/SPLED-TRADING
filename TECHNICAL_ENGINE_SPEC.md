# SPLED TRADING 3.6.6 — Signal Engine Contract

## Primary candidate definition

A candidate needs valid closed 15m and 5m OHLCV data. The 15m engine establishes direction using EMA9/21/50 ordering, price relative to EMA21 and Wilder DMI directional dominance. ADX strength is ranked, not a separate minimum gate. The completed 5m candle must have at least 0.50% high-low range, correct candle direction, >=0.30 body/range and close location >=0.62 LONG / <=0.38 SHORT.

15m ATR is still measured for sizing/structure, but no minimum ATR floor is used. Invalid/non-positive ATR and ATR above 3.00% are rejected. 15m price extension beyond 2.0 ATR from EMA21, extreme RSI exhaustion, strong opposite higher timeframe and confirmed opposing BTC regime remain protective gates.

## Optional context

1h/4h candles are optional; missing, stale or malformed context is treated as unavailable. A present, strongly opposing trend with ADX >=28 vetoes. Otherwise higher-timeframe direction affects ranking. RSI/MACD/relative volume/VWAP/swing structure are rank inputs, not duplicate hard direction filters.

The synchronized 100-level USD-M book may be sampled for the top five candidates with a 3.5-second global timeout. Its U/u/pu sequence integrity, spread and age are validated before use. Book imbalance, microprice and walls adjust rank only. It cannot block a candidate when the feed is unavailable.

The short-horizon path no longer queries per-symbol 1m CVD, premium/funding, OI-history or liquidation websocket/context. These inputs lacked validated incremental precision for this 5-minute decision horizon and added network requests. They may be reintroduced only after measured out-of-sample evidence.

## Mandatory execution/risk guards

- Initial and final executable bid/ask must be valid.
- Spread <=0.08%; final executable-entry drift from immutable scan-time entry <=0.10%.
- Signal age <=300 seconds, but age acceptance never overrides price-drift/spread guards.
- Structural stop and feasible target required. Stop risk <=2 ATR; target <=2 ATR.
- Net reward after fees/slippage/spread >=0.40%; net reward/risk >=1.30.
- Manual live only; no exchange order placement. Paper sizing/capital/risk policy remains intact.

The scanner validates up to 20 ranked technical candidates in bounded parallel work and publishes at most 10 after final quote validation. A confluence score is not a win probability.