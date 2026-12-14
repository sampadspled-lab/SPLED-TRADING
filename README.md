# SPLED TRADING 3.6.6 — Lean USDⓈ-M Futures Signal Engine

This is the existing SPLED TRADING Android app (`com.spledtrading.app`), upgraded in place. Version code: 33.

## What was removed

- Separate minimum 15m ATR floor: removed. A completed 5m 0.50% directional impulse and the fee-adjusted target/risk planner already test whether a setup has enough movement. The 3.00% extreme-volatility cap remains.
- ADX 14 as a mandatory 15m gate: removed. Direction still requires EMA 9/21/50 ordering, price on the correct side of EMA21 and directional DI. ADX now changes ranking only.
- Hard VWAP displacement veto: removed. VWAP is context/ranking only.
- Requiring 55+ 1h and 4h candles for every symbol: removed. These frames are optional context. When present, a strongly opposing trend (ADX >= 28) remains a veto; missing/stale context does not reject a primary setup.
- CVD one-minute candle requests, per-symbol funding requests, unused OI history, and liquidation websocket/pressure path: removed from the short-horizon decision path because they added extra requests/connection complexity without validated incremental 5-minute signal accuracy.
- Final shortlist starvation: now up to 20 candidates receive final executable-quote validation; at most 10 are published.
- Heavy depth bootstrap: limited to the top five candidates and a 3.5-second timeout. Order-book pressure/microprice/walls improve ranking only; a missing book does not erase the signal.
- Legacy Spot-only ML code: excluded. No unvalidated model influences Futures decisions.

## What remains mandatory

- Valid, fresh closed 15m and 5m candles, primary 15m directional EMA/DMI and a completed 5m directional range impulse of at least 0.50%.
- 15m ATR must be valid and not exceed the 3.00% extreme-volatility cap. No separate ATR minimum remains.
- Extreme RSI exhaustion guard; 2.0 ATR EMA21 no-chase guard. RSI, MACD, volume, VWAP, structure and available higher-timeframe context affect ranking, not repeated direction vetoes.
- Strong opposing 1h/4h trend when valid context data exists, and a confirmed opposing BTC regime remain protective vetoes.
- Executable spread <=0.08%, final entry drift <=0.10%, immutable scan-time entry/target/stop, structural stop, minimum 0.40% net reward after costs and minimum 1.30 net reward/risk.
- Paper/live sizing limits and maximum 15-minute holding policy are retained. Live exchange order placement is not implemented; live use remains manual.

## Data flow

The scanner discovers eligible USDⓈ-M perpetual contracts, ranks by liquidity/24h activity, deeply analyses up to 250 candidates, and validates up to 20 technical candidates with a fresh executable quote. It publishes at most 10. 1h/4h, order-book, funding/CVD/OI/liquidation are not permitted to block the primary scan if absent; the last four are excluded from the short-horizon path entirely.

The confluence score is a ranking score, not a calibrated win probability. Synthetic regression tests and Android CI do not prove live-market accuracy. Device/network testing and out-of-sample replay are still required before relying on signals.