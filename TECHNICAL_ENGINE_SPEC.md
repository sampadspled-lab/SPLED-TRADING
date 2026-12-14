# SPLED TRADING 3.6.3 — USD-M Signal & Feed Contract

## Mandatory connection state machine

1. REST is `verified` only after `/fapi/v1/time`, active USDT-M perpetual `exchangeInfo`, and a valid BTCUSDT futures `bookTicker` response all pass; device/server clock skew must be within five minutes.
2. WebSocket is `live` only after a valid, recent `bookTicker` event arrives for an allowed USDT-M symbol, bid/ask is valid, symbol type is UM when the merged stream supplies `st`, and the per-symbol `u` update ID advances.
3. `onOpen` means transport handshake only. It does not set the data feed to live.
4. A feed tick is stale after 15 seconds. REST fallback runs every five seconds only when the WebSocket stream has not delivered fresh valid events. Old cached values are cleared and never labelled live.
5. Handshake/data timeout is 12 seconds. Reconnect uses capped exponential backoff plus jitter. A live stream rotates before 23 hours. Slow handshake must be allowed its timeout window; old sockets are cancelled when their lifecycle ends.
6. HTTP 418/429 triggers a bounded cooldown. Regional/access 451, WAF 403 and other non-retryable 4xx responses are reported instead of being hidden by endpoint rotation. Network/5xx may retry official alternate hosts.
7. Public market-feed status and private account authentication are separate. No state may label a Binance account connected unless authenticated private account data exists.

## Local depth reconstruction

- Open one routed USD-M public diff-depth stream for the final shortlist and buffer events.
- Fetch `/fapi/v1/depth?symbol=...&limit=1000` snapshots while the stream is already open.
- Discard buffered events with `u < lastUpdateId`. The first event applied must bridge the snapshot (`U <= lastUpdateId <= u`).
- For every later event, require `pu == previous u`. If not, invalidate the book; never patch over a gap with a fresh timestamp.
- Apply absolute quantity values; quantity zero deletes the level.
- Snapshot records use local receive timestamps only. A previous/current pair must be fresh (<=3 seconds), near in time (<=2 seconds apart), and sequence-advancing.
- Analyze at most the top 100 levels per side: 5/10/20bp depth imbalance, distance-weighted pressure, microprice edge, spread, displayed wall concentration and liquidity stability. A gap/stale/malformed book rejects the signal.

## Signal decision order

1. Validate the latest closed 15m, 5m, 1h and 4h candles and enforce a frame-specific freshness limit.
2. Require 15m Wilder ATR(14) in the 0.80%–3.00% band.
3. Require EMA 9/21/50 direction agreement on 15m, 1h and 4h; use ADX/DMI and directional DI confirmation.
4. Require RSI regime, MACD histogram direction/strength, VWAP, relative volume and confirmed HH/HL or LL/LH pivots.
5. Require a closed 5m trigger and reject the wrong-side liquidity sweep/rejection.
6. Require non-conflicting BTC 15m/1h/4h regime. Unknown/mixed regime is a no-trade state.
7. Create a single immutable entry from ask (LONG) or bid (SHORT); compute structural stop, opposing pivot target and a one-bar 15m empirical volatility envelope.
8. Require a recent six-candle 1m taker-volume delta proxy aligned with the side; do not label it full trade-by-trade CVD.
9. Require sequence-correct depth imbalance/microprice/spread/stability, current mark/funding with mark-book basis within 0.50%, and at least two recent 5m OI observations. OI history older than ten minutes or a contraction beyond 1% rejects the candidate.
10. Require funding not crowded against the direction. Optional force-order liquidation snapshots can veto clearly opposing/mixed pressure, but are not treated as a continuous liquidation tape.
11. Re-fetch executable bid/ask. Reject spread >0.08%, entry drift >0.10% or signal age >120 seconds. Never move the signal entry, TP or SL to match the newer quote.
12. Require minimum 0.40% estimated net target and net reward/risk >=1.30 after configured fees, slippage and spread.

## Output semantics

The maximum ten displayed candidates must have symbol, side, immutable entry, target, stop, net RR, 15m volatility envelope, MTF alignment, structure, quality rank, BTC regime and current funding/OI/flow context. A missing gate is a rejection, not a fabricated value. Rejection diagnostics preserve specific data/connection reasons.

The 0–99 quality score ranks technical confluence; it is not a probability or win-rate estimate. This app provides paper trading and manual live-trade guidance only. It does not authenticate a Binance account, send exchange orders, set exchange-side stops or automatically close live trades.