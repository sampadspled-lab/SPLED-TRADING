# SPLED TRADING 3.6.5 — USD-M Signal Engine Contract

## Hard safety/data gates

1. Only active USDT-M perpetual contracts are eligible; candle frames must be valid and closed.
2. 15m ATR(14) must be between 0.45% and 3.00%; the completed 5m candle must show at least 0.50% high-low range, close in the trade direction with sufficient candle body and relative volume, and not be overextended from EMA9.
3. 15m and 1h EMA 9/21/50 + ADX/DMI direction must agree. A strongly opposing 4h direction with ADX >= 26 rejects; neutral/weak 4h context is retained with lower confluence score.
4. BTC confirmed BULL/BEAR direction opposing the proposed trade rejects. MIXED/SIDEWAYS/UNKNOWN is uncertainty context and receives a score penalty; it is not a global scanner kill-switch.
5. RSI regime, MACD directional continuity, relative volume, confirmed structure, VWAP context and anti-chase extension are evaluated with the thresholds documented in `TechnicalConfluenceEngine.kt`.
6. A materially opposing closed 15m liquidity sweep/rejection rejects the candidate.
7. Structural stop, opposing confirmed pivot target and empirical next-15m range must support at least 0.40% net target and 1.30 net reward/risk after 0.075% per-side fees, configured slippage and spread.
8. Scan-time executable entry remains immutable; final quote must pass spread and 0.10% drift guard.

## Context / ranking inputs (not blanket vetoes)

- 4h alignment strength, BTC uncertainty, MACD acceleration, volume strength and partial-vs-full structure rank candidate quality.
- Multi-band order-book imbalance, distance-weighted pressure, microprice, wall concentration and depth stability rank quality. A balanced book is allowed; materially opposing pressure, stale/gapped sequence, crossed/invalid book, excessive spread or unstable liquidity still vetoes.
- Six closed 1m taker-buy-volume observations provide an approximate CVD/delta proxy. Only materially opposing delta vetoes.
- Fresh funding/mark-price data may veto clearly crowded funding. Temporary funding endpoint gaps are recorded as unavailable context, not a signal-wide kill-switch.
- OI history is contextual; missing/stale OI does not block a candidate. Large expansions may improve ranking; contraction is not automatically interpreted as bearish because squeezes can occur during OI contraction.
- Mixed liquidation prints are contextual; only clearly opposing material liquidation pressure vetoes.

## Diagnostics

The technical engine exposes `analyzeDetailed()` with the first failed gate. The scanner preserves that reason by candidate stage. It should never collapse all technical rejections to `Technical confluence / ATR / structure gate`.

## Important semantics

- A confluence score is not a probability or win-rate claim.
- No trade should be invented to satisfy a minimum signal count.
- Missing/stale market data is never fabricated as fresh.
- This is paper trading and manual live guidance only; it does not send exchange orders or install exchange-side stop-loss orders.

The scanner may produce up to ten signals after final validation of a ranked shortlist of up to twenty candidates; it must not stop after the first ten technical candidates if those fail the later data-quality gates.