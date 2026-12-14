# Network & USD-M Feed Audit — SPLED 3.6.5 (inherited market-feed hardening)

## Root defects addressed

- A WebSocket `onOpen` callback had been shown as Connected before any market event. The UI now distinguishes `socket open / awaiting first valid USD-M event` from a data-verified `Live` state.
- A manual UI socket with no `onOpen` callback could wait indefinitely because its timeout was based on the first tick. A dedicated connection-attempt timer now expires it.
- The foreground-service retry loop could cancel a slow TLS/WebSocket handshake after a two-second delay. It now waits the configured handshake timeout before retrying, then uses bounded exponential backoff/jitter.
- Changing tracked symbols or switching between manual mode and paper mode could cancel the Compose effect without closing the old socket. The effect now closes its WebSocket and cancels its fallback job in `finally`.
- REST polling previously continued every second even when WebSocket ticks were fresh. It now runs every five seconds only when WS is absent/stale, and pauses while WS is fresh.
- Manual/read-only mode previously had no REST price fallback. It now has the same stale-only five-second public quote fallback as the foreground paper service.
- Persisted price snapshots could be displayed indefinitely or labelled as a live tick. Prices now have a 15-second freshness window and expose `WEBSOCKET`, `REST_BACKUP`, `REST_SCAN_SNAPSHOT` or stale status accurately.
- A market ticker frame is not accepted merely because it parses. It must match a tracked USDT-M symbol, have valid event time and non-crossed prices, carry UM symbol type where available, and advance its symbol update ID.
- REST verification previously checked only server time. It now also checks active USDT-M perpetual metadata and a real BTCUSDT bid/ask quote.
- Per-candidate API/network failures were collapsed into generic “Market data unavailable”. The scan now preserves endpoint/HTTP diagnostics and the final rejection list identifies failed order-book, flow, funding, OI, liquidation or entry-validation gates.
- A REST depth snapshot pair did not guarantee a continuous order-book update chain. The scan now rebuilds a short-lived local book from the public diff-depth stream and verifies `U/u/pu` sequence continuity against a REST snapshot.

## Intelligence added / strengthened

- Closed-bar freshness checks for 15m, 5m, 1h and 4h frames.
- Six closed 1m taker-volume delta aggregation with freshness gate.
- OI requires multiple recent 5m observations; stale/missing history and sharp contraction reject.
- Current mark price is checked against the reconstructed book midpoint before using funding context.
- Order-book sync and both comparison snapshots must be current and close in time.
- Existing MTF trend, BTC regime, ATR/ADX/DMI, MACD/RSI, VWAP, relative volume, confirmed pivots, liquidity sweep, funding, OI, liquidation, structural stop/target and final no-chase quote gates remain in force.

## Regression validation

- New `MarketFeedPolicyTest`: a transport handshake is not live data; data freshness expires; update IDs must strictly increase; COIN-M events cannot pass USD-M filtering; reconnect delays are bounded.
- New `UsdMDepthBookSyncTest`: buffered update bridges REST snapshot; subsequent `pu` chain is required; a gap invalidates the local book; stale/unsupported symbols are rejected; timestamps retain real receive times so an old buffered update cannot be made artificially fresh.
- Additional Kotlin smoke harness was run locally for feed freshness, merged symbol type filtering, update-book bridging, sequence-gap rejection and stale-book expiry. Android Gradle build and complete JUnit run are re-run for version 3.6.5 in CI.

## Boundaries

No mobile carrier/VPN/network path can be confirmed from the build runner. The new in-app diagnostics are designed to distinguish public REST market access from ticker WebSocket, sparse liquidation stream and private account authentication. Binance public data can still be blocked by a carrier/region, rate limited or interrupted. Manual live execution only; no private account API or exchange orders.

## 3.6.5 signal-candidate availability

The signal pipeline no longer treats neutral order-book imbalance, missing OI history, temporary funding-index gaps, mixed liquidation flow, neutral/unknown BTC context, or a neutral/weak 4h trend as automatic global vetoes. Data-integrity checks (freshness, local depth sequence, quote spread, final executable entry drift) remain mandatory. A wider ranked shortlist of up to 20 candidates is checked for final depth/flow confirmation; at most 10 are published.