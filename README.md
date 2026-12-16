# SPLED TRADING 2.9.7 — USDⓈ-M Futures

Android technical market-analysis and paper-trading app for Binance USDⓈ-M USDT perpetual contracts.

## Source baseline

- Exact base: successful Actions run [47839754978](https://github.com/sampadpadhi777-cmd/SPLED-TRADING/actions/runs/47839754978).
- Baseline commit: `b2790521815fc726276bd169061c760c942c8920`.
- The upgrade branch retains the supplied baseline application and now uses an adaptive short-term technical-only movement engine.
- The 3.6.x source tree is not used in this branch.

## Next-five-minute technical engine

- One-minute closed candles time the entry; completed five-minute candles confirm the short-term regime.
- Wilder RSI 7 and 14, RSI slopes, five-minute RSI context and confirmed pivot divergence.
- EMA 9/21 trend alignment, MACD histogram momentum, rolling VWAP, relative volume and candle structure.
- BTC five-minute regime is a context penalty, not a standalone direction trigger.
- Current bid/ask spread is checked before a signal is eligible.
- The top 500 liquid/momentum-ranked eligible contracts receive detailed 1m/5m analysis, using six bounded concurrent workers and a process-wide scan lock.
- Entry fill estimates use a fresh top-of-book ask for LONG or bid for SHORT; the paper engine does not add entry slippage twice.
- Exit planning retains residual slippage plus half-spread, and the live risk/reward gate includes stop-side fees and slippage.
- Signal freshness is limited to two minutes; live entry drift is limited to 0.15%.
- Direction requires strong confluence. Otherwise the engine returns no trade.

## Entry, target, stop and costs

- The target is selected as 0.40% or 0.70% **net** based on the filtered ATR move estimate.
- Fee model: 0.0375% per side, 0.075% complete round trip.
- Estimated execution includes 0.05% base slippage per side plus half the observed spread per side; spreads above 0.08% are rejected.
- Stop is structural, with a 0.08–0.65% stop-distance gate and at least 1.25 reward/risk after recalculating from the live entry.
- Paper P&L and paper exit calculations use the same fee and slippage rates as signal target planning.

## Operating scope and limits

- USDⓈ-M USDT perpetuals only.
- Maximum five simultaneous paper positions; $50,000 notional cap per position.
- Existing simulated-wallet risk ceilings are retained.
- Mark price is used for paper position monitoring. Funding is displayed but not charged in paper P&L.
- Live exchange order placement is not implemented; the app remains a paper-trading build.
- No ML model is loaded or used. Signal direction is technical-only.
- ATR-based move estimates are filters, not calibrated probabilities or guaranteed forecasts. Build/test success does not establish trading accuracy.

## Validation

GitHub Actions runs Android unit tests, assembles the debug APK, checks the APK file and records its SHA-256 digest. Directional quality still requires a cost-aware out-of-sample walk-forward test and forward paper trading before live reliance.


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
