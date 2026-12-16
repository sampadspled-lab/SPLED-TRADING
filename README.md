# SPLED TRADING 2.9.8 — USDⓈ-M Futures

Android technical market-analysis and paper-trading app for Binance USDⓈ-M USDT perpetual contracts.

## Source baseline and scope

- This upgrade starts exclusively from the 2.9.7 source on `upgrade/run-47839754978-next5m`, baseline commit `96adcac496fe98da7d18ec7d04dfaad4fe5100d5`.
- No 3.6.x, 3.7.x, or unrelated application source is mixed into this upgrade.
- USDⓈ-M USDT perpetuals only. No ML.
- Public market data only; no exchange credentials are needed for analysis.
- Live exchange order placement remains disabled. The app provides analysis and paper trading for manual decision-making.

## Signal and market intelligence

- The base scanner keeps its completed 3-minute technical engine and examines up to 500 eligible contracts ranked by turnover and movement.
- Original seven votes remain: EMA, RSI slope, momentum, MACD, relative volume, candle strength/breakout and VWAP.
- ATR, Wilder ADX/+DI/-DI, taker-buy volume, ATR expansion, structural swing room and wrong-way checks remain visible in the signal reasoning.
- A bounded shortlist of up to 40 preliminary candidates receives additional 15-minute and 1-hour trend context, BOS/liquidity-sweep structure, 5/10/20-bar taker-flow delta, relative strength versus BTC, open-interest change snapshots, and order-book depth imbalance.
- These additional layers adjust candidate ranking only. Missing feeds and conflicting context do not create new hard vetoes; the existing executable-quote, freshness, structural-stop and risk safeguards remain.
- Extra market-data calls are bounded to four concurrent shortlisted candidates to avoid expanding the 500-symbol scan into an unbounded request burst.

## Fixed entry, exits and cost model

- Each accepted live-analysis card contains one fixed executable entry based on the correct bid/ask side plus residual slippage. The paper position uses that same entry.
- The target adapts to movement capacity and opposing market structure, within the 0.40%–0.70% gross target band.
- Structural invalidation determines the stop; risk and position-size limits remain in force.
- Fee model: 0.075% for the complete round trip. Estimated execution slippage and observed spread are accounted for separately.
- BTC regime and advanced market context are soft score modifiers, not direction-only triggers or hard trade filters.

## Readiness and evidence

- A successful compile or synthetic unit test does not prove live trading accuracy.
- No calibrated win probability or win-rate claim is made. Real-money confidence requires a cost-aware, out-of-sample walk-forward replay and forward paper-trading results across multiple market regimes, including LONG and SHORT breakdowns.
- Treat the app as analysis/paper-trading support until that validation evidence is available.

## Validation

GitHub Actions runs Android unit tests, assembles the debug APK, checks the APK file and records its SHA-256 digest.

## 2.9.4 adaptive short-term movement

- Removed the fixed five-minute signal horizon and five-minute confirmation gate.
- Scans up to 500 ranked USDT-M perpetual contracts using one-minute technical bars as input only; the signal horizon is adaptive, not a fixed timer.
- Looks for directional momentum, EMA alignment, RSI slope, MACD momentum, relative volume, candle strength and short-range breakout structure.
- Requires technical capacity for at least 0.40% gross price movement; the displayed net estimate deducts the 0.075% round-trip fee and estimated slippage.
- Signals are still rejected when executable spread, quote freshness, structural stop, or net reward/risk checks fail. No win-rate promise is made.


## Wrong-way trade guard (2.9.4)

- Rejects a candidate when its last three completed one-minute closes are not directionally aligned, short momentum is against the trade, EMA8 slope/price alignment has turned adverse, or the latest candle shows a strong rejection wick / micro-structure reversal.
- Rechecks the live last price, mark price and executable bid/ask side before accepting a signal. If any confirms more than 0.12% adverse movement from the signal reference, the candidate is rejected.
- These filters reduce common counter-momentum entries but cannot eliminate gaps, sudden news moves, liquidation spikes or slippage; they do not guarantee loss-free trading.


## 2.9.4 deep-scan reliability corrections

- The full ranked 500-symbol scan now reports live progress so the UI distinguishes a running deep scan from an idle scanner.
- Executable bid/ask quotes are refreshed after historical analysis and as close as possible to final candidate verification. The earlier implementation used the pre-scan book snapshot, which aged out during a long full-universe scan and could reject every candidate as stale.
- The closed-candle freshness window now accommodates the full scan duration, while latest price, mark price, bid/ask drift and direction checks still veto stale or adverse entries.
- Momentum filters were calibrated to admit more valid short-term setups without disabling the wrong-way guard. The minimum 0.40% gross move, spread, structural stop and net risk checks remain.


## 2.9.5 — deep-scan reliability

- Displays deep-scan progress in the Markets page and Home status instead of showing no visible activity until the scan completes.
- Scans up to 500 ranked USDT-M perpetual contracts using bounded parallel one-minute candle requests.
- Refreshes executable book quotes after historical deep analysis, immediately before final candidate verification. This fixes the stale 10-second book-snapshot problem in long scans.
- Allows a bounded five-minute signal-age window for the full-universe scan, but still requires fresh post-scan bid/ask, mark price, entry drift and live wrong-way checks.
- Calibrates the short-term momentum gates and reward/risk floor to reduce false zero-signal outcomes without removing spread, structural stop, gross-move or direction protections.
- Keeps the requested 0.40% minimum gross movement target and 0.075% complete round-trip fee model.


## 2.9.6 — adaptive movement and signal-flow simplification

- Removed the one-minute scanner dependency and retired the unused fixed five-minute engine. The scanner uses completed 3-minute source bars only; this is not a three-minute forecast horizon or time-based exit.
- Simplified confluence across EMA, RSI movement, MACD, short-range momentum, volume, candle structure and VWAP. Relative volume is a vote/bonus rather than a mandatory condition.
- Simplified the wrong-way veto: materially adverse momentum, confirmed EMA reversal or an extreme opposite rejection wick still blocks an entry, without demanding every recent bar to align.
- Verifies every preliminary candidate instead of only the top 20.
- Futures mark/index data is optional when fresh last price and executable bid/ask are available. Live quote freshness and direction checks remain.
- Removed the strict 1:1 net reward/risk veto that suppressed many 0.40% gross-target candidates. Structural stops and paper position-risk ceilings remain active.
- Preserved the requested 0.40% gross move target and 0.075% complete round-trip fee model; spread is bounded at 0.12%.


## 2.9.7 — fixed entry and movement-aware exit intelligence

- Live signal cards now show exactly one fixed, executable entry price. It is the verified bid/ask side plus residual entry slippage; duplicate reference, dip and confirmation prices have been removed from the signal model and UI.
- Exit target is derived from the movement-capacity estimate and nearby opposing swing structure, within the 0.40%–0.70% gross target band. The app reports net estimate separately after the configured complete round-trip fee and execution costs.
- Preserved the original seven directional checks (EMA, RSI, momentum, MACD, relative volume, candle strength/breakout and VWAP) and ATR-based structural stop.
- Added Wilder-smoothed ADX/+DI/-DI, Binance kline taker-buy volume pressure, relative ATR expansion and volume-confirmed breakout confluence as soft scoring inputs rather than mandatory filters.
- Fast-mover universe ranking now weights 24-hour move, 24-hour high/low range and quote turnover, while still scanning up to 500 eligible liquid USDT-M perpetual contracts.
- BTC 3-minute market regime is a small scoring context only; it never forbids a signal direction.
- A nearby opposing swing with insufficient room for the minimum gross target invalidates the setup. No alternate entry prices are proposed.
