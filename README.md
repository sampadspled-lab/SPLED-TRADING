# SPLED TRADING 2.9.15 — USDⓈ-M Futures

Upgrade base: verified SPLED TRADING 2.9.10 source branch; this release increments the Android version code for safe in-place installation.

Android technical market-analysis and paper-trading app for Binance USDⓈ-M USDT perpetual contracts.

## Source lineage and scope

- Upgrade lineage starts exclusively from the 2.9.7 source on `upgrade/run-47839754978-next5m`, baseline commit `96adcac496fe98da7d18ec7d04dfaad4fe5100d5`.
- 2.9.8 added soft 15m/1h, structure, flow, relative-strength, OI and order-book context.
- 2.9.9 added version-scoped forward paper validation metrics.
- 2.9.10 expires stale persisted ticker and mark-price data after five seconds; the strategy validation epoch remains continuous from the 2.9.9 strategy.
- No 3.6.x, 3.7.x, or unrelated application source is mixed into this upgrade.
- USDⓈ-M USDT perpetuals only. No ML. Public market data only.
- Live exchange order placement remains disabled. The app provides analysis and paper trading for manual decision-making.

## Signal and market intelligence

- Completed 3-minute technical engine scans up to 600 eligible contracts ranked by turnover and movement.
- Six independent directional votes cover EMA, RSI slope, momentum, MACD, candle structure/breakout and VWAP; relative volume is a directional confirmation/score input, never a shared LONG-and-SHORT vote.
- ATR, Wilder ADX/+DI/-DI, taker-buy volume, ATR expansion, structural swing room and wrong-way checks remain.
- Up to 40 preliminary candidates receive 15-minute and 1-hour trend context, BOS/liquidity-sweep structure, 5/10/20-bar taker-flow delta, relative strength versus BTC, open-interest change snapshots and order-book depth imbalance.
- Extra context adjusts ranking only. Missing feeds or conflicting context do not create new hard vetoes; executable-quote, freshness, structural-stop and risk safeguards remain.
- Advanced requests are bounded to four concurrent shortlisted candidates.

## Fixed entry, exits and fees

- Each accepted signal shows one fixed executable entry using the appropriate bid/ask plus residual slippage. Paper positions use that same entry.
- Target adapts to movement capacity and nearby opposing structure. The gross floor can move below 0.40% only when observed spread/slippage still supports at least 0.15% estimated net return; maximum gross target remains 0.70%.
- Structural invalidation determines the stop.
- There is no clock-based exit for an open paper position: the position remains open until its stop, take-profit or manual close.
- Complete round-trip fee is 0.075%; estimated execution slippage and spread are accounted separately.

## Forward paper validation

- Closed trades retain opening timestamp and entry notional; realised net P&L includes configured fees and estimated slippage.
- Validation metrics exclude legacy history and start from a dedicated 2.9.9 strategy epoch.
- Portfolio displays closed-trade count, net win rate, average net return per trade, profit factor, closed-trade drawdown and separate LONG/SHORT results.
- Drawdown uses closed trades only; open-position excursions are not included.
- These metrics are evidence for review, not an automatic real-trading approval.

## Readiness

- Build success and synthetic tests do not prove live trading accuracy.
- Real-money confidence still requires cost-aware out-of-sample walk-forward replay and forward paper results across multiple market regimes, including separate LONG/SHORT performance.
- Until that evidence exists, treat this as an analysis and paper-trading system, not a real-trade-ready approval.

## 2.9.14 manual feed isolation and directional audit

- Paper-account values are denominated in INR: the ₹350,000 starting balance and ₹50,000 per-position notional cap are converted to USDT using a daily cached USD/INR reference rate. A fallback rate is used if the free rate feed is unavailable. Paper sizing applies no more than 5x leverage.
- Manual execution cards size an indicative quantity from the structural stop, estimated fees, spread/slippage, Binance market-order lot step and the ₹12,000 / 5x manual account profile. The guide reserves ₹2,400 margin per slot, ₹150 default stop risk per slot, ₹250 absolute per-trade ceiling and ₹750 aggregate open-risk ceiling; it never places orders.
- A manual market scan starts a market-data-only foreground service so per-second symbol ticks continue without starting paper auto-trading. Signal cards are hidden when their per-symbol tick is older than five seconds, price drifts more than 0.20%, the target/stop corridor is crossed, or the source candle expires.
- Deep analysis capacity increases to 600 ranked USDT-M contracts so the scanner can include the full 510+ eligible universe when available.
- Paper ledger now deducts/credits a funding settlement once when a position crosses its scheduled funding timestamp; funding is part of realised and unrealised P&L.
- The one-time unit migration clears old virtual open positions, converts legacy history to INR for display using the current reference rate, and starts a fresh forward-validation epoch so old 1:1 USD/INR results cannot contaminate new statistics.
- Forward-paper returns now divide INR P&L by INR notional. Legacy history is converted to INR for display but excluded from the new validation epoch; any old virtual open positions are cleared during the one-time unit migration so they cannot be mis-sized under the corrected conversion.

- Scanner synchronises handset time against Binance server time before candle-close, mark-price and quote-freshness comparisons; the offset is rechecked every five minutes.
- A signal sourced from 3-minute candles expires after nine minutes only while it is waiting for entry; this protects against stale entry prices and does not time-close an open position.
- Paper positions have no maximum holding duration. They remain open until the structural stop, net take-profit or a manual paper close occurs.
- Fast-target priority ranks valid candidates by target distance relative to estimated gross movement capacity (lower relative effort first); technical score breaks ties. This is a ranking estimate, not a promised target time or win probability.
- CI artifact names identify the actual release version.

## 2.9.14 manual feed isolation and directional audit

- The Live Signal feed is a fixed snapshot from the last successful manual scan. Live ticker updates do not mutate, hide, reprice or reorder the snapshot; it changes only when the user runs Scan Market again.
- Fixed entry, target, structural stop, signal order, scan timestamp and manual quantity guide remain frozen for that scan. The live chart/market ticker continues updating separately. Before manual execution, compare the current chart price to the fixed scan entry and rescan when the quote is no longer current.
- Background virtual auto-trading keeps its independent 60-second market scans and can open new paper positions from its own scan results while Auto is running. Those background scans do not replace the manual Live Signal snapshot.
- Direction analysis evaluates LONG and SHORT independently. Each side must meet its own directional-vote and wrong-way checks. If the initially stronger vote side fails, the opposite side can be selected only when it independently qualifies.
- Strong ADX/DMI and taker-buy/sell evidence agreeing against one side veto that side. If neither direction is sufficiently clear, the engine returns no signal rather than blindly reversing.
- These are technical decision rules, not a claim that reversals or wrong-way trades can be eliminated.

## 2.9.15 — full two-sided qualification and cost-aware small targets

- LONG and SHORT candidates are carried independently through movement-capacity, opposing-swing room, structural-stop and estimated-net-return checks. A side that fails a complete-plan check no longer prevents the opposite independently qualified side from being considered.
- When both complete plans qualify, the engine selects only with a minimum score edge; near-tied directions remain NO TRADE.
- Relative volume is no longer counted as a direction vote for both sides. It contributes only as supportive strength when candle structure/breakout agrees with that direction.
- The gross target floor is adaptive to spread and exit slippage, with a 0.30% absolute floor and a 0.15% minimum estimated net target. The scanner repeats the net threshold using the final executable bid/ask before displaying a signal.
- These are technical rule changes, not a measured win-rate improvement or a guarantee of correct direction. Forward paper results remain necessary before considering real-money execution.

## Validation

GitHub Actions runs Android unit tests, assembles the debug APK, checks APK integrity and records SHA-256.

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

- The full ranked 600-symbol scan now reports live progress so the UI distinguishes a running deep scan from an idle scanner.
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
- Fast-mover universe ranking now weights 24-hour move, 24-hour high/low range and quote turnover, while still scanning up to 600 eligible liquid USDT-M perpetual contracts.
- BTC 3-minute market regime is a small scoring context only; it never forbids a signal direction.
- A nearby opposing swing with insufficient room for the minimum gross target invalidates the setup. No alternate entry prices are proposed.
