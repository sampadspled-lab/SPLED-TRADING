# SPLED TRADING 2.9.18 — USDⓈ-M Futures

Android technical market-analysis and paper-trading app for Binance USDⓈ-M USDT perpetual contracts.

## Source lineage and scope

- 2.9.18 continues the separate manual-trading evidence branch from 2.9.17, retaining the 2.9.x technical-only signal engine.
- The 2.9.18 strategy epoch is isolated from all prior paper history; 2.9.17 and older outcomes are not counted as evidence for the updated rules.
- No ML model is used. The scanner uses public Binance USDⓈ-M data only.
- Live exchange account authentication and order placement are not implemented; REAL mode is read-only.
- USDⓈ-M USDT perpetuals only. No ML. Public market data only.
- Live exchange order placement remains disabled. The app provides analysis and paper trading for manual decision-making.

## Signal and market intelligence

- The scanner analyses up to 500 eligible liquid USDT-M contracts on completed 5-minute bars and runs a separate 1-minute quick scan on the top 100 most active/liquid candidates. The 500-contract universe is ranked by normalized quote turnover, 24-hour range, recent movement and observed spread quality; liquidity and execution quality carry more weight than an outsized 24-hour pump.
- 1-minute analysis starts as soon as each top-ranked symbol's completed 5-minute context is ready, in parallel with the remaining 5-minute universe scan. It no longer waits for all 500 5-minute requests. One-minute direction uses a 4/7 vote floor with a one-vote edge, but must still align with the completed 5-minute EMA8/EMA21 trend and pass the wrong-way, structural, cost and final executable checks. Five-minute direction uses 4/7 votes with a two-vote edge, but now additionally requires at least one independent aligned confirmation: DMI/ADX, taker-buy/sell pressure, or a volume-confirmed breakout. The 1-minute impulse floor adapts to ATR (minimum 0.04%).
- Both horizons use the same structural stop, cost-aware target, live quote, spread, signal-age and net reward/risk checks. Duplicate same-symbol setups are reduced to the single highest-ranked executable opportunity.
- Each signal displays an estimated time-to-target and ranking score. ETA is a momentum/ATR heuristic, not a probability or exit trigger; the separate paper-position cap is 15 minutes. The visible technical score is a confluence score, not a win probability; no calibrated hit-rate is currently available. Paper records store estimated and actual holding time for later evaluation.
- Original seven votes remain: EMA, RSI slope, momentum, MACD, relative volume, candle strength/breakout and VWAP. Primary 5m direction requires a two-vote edge and at least one independent DMI/taker-flow/volume-breakout confirmation. Faster 1m direction allows 4/7 with a one-vote edge only because its candidate must also align with the completed 5m EMA trend and pass all remaining direction, structure, cost and live execution checks.
- ATR, Wilder ADX/+DI/-DI, taker-buy volume, ATR expansion, structural swing room and wrong-way checks remain.
- Up to 12 preliminary candidates receive optional 15-minute and 1-hour trend context, BOS/liquidity-sweep structure, 5/10/20-bar taker-flow delta, relative strength versus BTC, open-interest change snapshots and order-book depth imbalance.
- 15m/1h trend, BOS/liquidity, taker flow, BTC relative strength, OI and book depth are ranking context. A final paper entry additionally requires a fresh executable quote, fresh mark/index/funding schedule, intact direction, structure and risk checks.
- The 5-minute universe scan is bounded to 12 concurrent requests and the parallel 1-minute scan to six concurrent requests over 100 candidates. Optional advanced-context requests remain bounded to four concurrent candidates with a 12-candidate shortlist.

## Multi-horizon ranking

- Candidate ranking prioritises confluence quality, net reward/risk, expected net return and spread quality; estimated target speed provides a secondary efficiency boost. A weak fast setup cannot outrank a materially stronger setup solely because it is faster.
- The ETA uses recent three-bar directional momentum and ATR scaled by the source timeframe, capped as a display estimate only. It is not a calibrated hit probability. Paper positions close on structural stop, planned extension target, retracement to the armed +0.40% net floor, or the 15-minute maximum holding time.
- Binance exchange time is sampled at the start of each scan. Forming-candle exclusion, signal freshness and funding settlement windows use the validated exchange-clock offset; a slow or implausible clock sample causes the scan to fail closed.
- Advanced relative strength is compared on common Binance kline close timestamps. One-minute candidates use their own one-minute bars and matching BTC one-minute benchmark for structure, taker delta and relative strength; five-minute candidates use their matching five-minute bars.

## Fixed entry, exits and fees

- Each accepted signal shows one fixed executable entry using the appropriate bid/ask plus residual slippage. Paper positions use that same entry.
- Paper exits use mark price. Priority is structural stop, planned extension target, armed +0.40% net profit-floor retracement, then the 15-minute time exit. The floor arms only after price first reaches its net-equivalent level; if the move extends toward +0.70% net, the paper position exits on a retracement to the floor. Actual P&L still includes fees, slippage and reconciled funding, so a mark trigger is not a guaranteed realised return.
- Structural room and measured movement capacity cap the gross target (maximum 1.20%). Every published plan must clear at least +0.40% net after the 0.075% round-trip fee and estimated slippage; if structure cannot provide that room, the setup is rejected. The extension target can reach +0.70% net only when the measured movement envelope supports it. Paper positions arm the +0.40% net floor on first touch and close on a retracement to that floor.
- Structural invalidation determines the stop. The final executable quote must still offer at least 1.30 net reward/risk.
- Maximum quoted spread is 0.08%; signal age is capped at 180 seconds for 1m and 300 seconds for 5m. The relaxed 1m age is still bounded by live last/mark/quote drift, current price remaining between stop and target, direction-intact and fresh order-book checks. Entry drift is scaled by target and timeframe (hard cap 0.20% for 1m and 0.30% for 5m); current bid/ask, mark, target, structural stop and net R:R are rechecked before publishing.

## Manual live position sizing preview

- The Settings screen has a separate manual-live sizing preview for a ₹12,000 account, 5x maximum leverage, ₹250 per-trade stop-risk ceiling and ₹750 aggregate open-risk ceiling.
- It sizes the top verified signal using its executable entry, structural stop, the 0.0375% per-side fee and estimated stop-exit slippage. It deducts margin already in use and risk from existing manual Binance positions.
- The user must enter a fresh USDT/INR conversion and current Binance open margin / aggregate stop risk. The preview does not connect to the account, place or manage live orders, or use the $350,000 paper wallet. The 0.40%-to-0.70% profit-lock logic and 15-minute hard exit apply to paper positions only; live trades remain manual.
- Quantity is a raw estimate; always round down to the contract's Binance step size and verify current filters, mark price, available balance, liquidation and funding before manually placing an order.

## Live order-flow and liquidity intelligence (2.9.18)

- A separate Binance USD-M `/public/stream` connection tracks aggregate trades and 100ms diff-depth for up to 12 shortlisted contracts. It is separate from the `/market/stream` ticker/mark-price connection.
- The local L2 book is built from a REST depth snapshot plus buffered diff events. The initial update must bridge `lastUpdateId`; each subsequent event must satisfy Binance `pu == previous u`. A sequence gap invalidates the book and triggers resynchronization. Zero quantity removes a level. Unsynchronized or stale books produce no flow metrics.
- Rolling 30-second metrics include top-10 notional depth imbalance, best-level order-flow imbalance, aggressive taker buy/sell pressure from `aggTrade`, microprice bias, potential absorption and observed long/short liquidation snapshots. Binance `!forceOrder@arr` exposes only the largest liquidation order per symbol per 1000ms; its values are partial snapshots, not complete liquidation volume. `SELL` forced orders are classified as long liquidations and `BUY` forced orders as short liquidations using last-fill quantity to avoid cumulative double counting. Liquidation metrics are recorded for research but do not add directional score points until validated. Absorption is a heuristic, not proof of spoofing or a guaranteed reversal.
- Fresh order-flow metrics influence candidate ranking only. Missing, stale or unsynchronized flow is neutral and does not suppress a valid base technical setup. These live metrics have no historical L2 replay proof yet. One-second feature snapshots (including midpoint and executable best bid/ask) are written to app-private hourly CSV files with a 100 MiB rolling storage cap. Full raw depth diffs are not retained, so this is feature-history capture rather than tick-perfect historical L2 replay.
- Fee assumption for this strategy epoch is 0.075% round trip (0.0375% per side), plus configured spread/slippage estimates. Exchange commission tiers and realised fills can differ.

## Forward paper validation

- Open and closed paper records retain their entry-time funding schedule, settlement timestamps and funding cashflows. Realised/unrealised P&L includes entry/exit fees, estimated slippage and reconciled Binance funding settlements.
- Validation metrics use a dedicated 2.9.18 order-flow/net-floor/15m-exit strategy epoch; all pre-2.9.18 outcomes are excluded from this strategy's evidence.
- The Markets screen shows a scan funnel from eligible contracts and 1m/5m bars analysed through raw plans, deduplicated setups, live executable setups and published signals. Exact rejection reasons are persisted for both manual and background Auto Paper scans. The portfolio shows separate 1m/5m performance, LONG/SHORT results, ETA versus actual holding time, mean ETA error, drawdown, open P&L and strategy-only net account P&L.
- The paper evidence floor requires at least 100 closed trades in each of four cells (1m LONG, 1m SHORT, 5m LONG, 5m SHORT; at least 400 total), positive net expectancy in every cell, and a 95% Wilson lower bound above 50% in every cell. The 2.9.18 validation epoch is separate from 2.9.17 and 2.9.13/2.9.14/2.9.15/2.9.16 results. It also requires positive net expectancy, profit factor ≥1.10 in each horizon, overall profit factor ≥1.20, closed-trade drawdown ≤5%, positive strategy-only account P&L, and fully reconciled funding. The Wilson calculation assumes independent outcomes; clustered trades can overstate certainty. A pass is not live-trading approval.
- Drawdown uses closed trades only; current total account P&L includes open P&L at the latest mark but is not an intratrade peak-to-trough drawdown series. USDT values are displayed using a 1:1 USD estimate.
- These metrics are evidence for review, not an automatic real-trading approval.

## Readiness

- The mark-price WebSocket updates open paper positions while the foreground service is active. Per-position mark freshness is monitored and stale feeds trigger reconnect attempts.
- The service is declared as a user-started `specialUse` foreground service, avoiding Android 15's six-hour `dataSync` limit. The ongoing notification must stay visible; force-stop and manufacturer battery controls can still interrupt it. Google Play release may require approval for this foreground-service subtype.
- Funding cashflows are reconciled from Binance USDⓈ-M funding-rate history using the exchange settlement timestamp, funding rate and settlement mark price. History catch-up is paginated; duplicate settlements are ignored. A due but unconfirmed settlement blocks the paper-evidence indicator instead of silently treating funding as zero.
- Build success and synthetic tests do not prove live trading accuracy. Even a passed paper evidence floor does not establish a calibrated win probability. Readiness still requires a clean, cost-aware chronological out-of-sample walk-forward replay across trending, ranging and high-volatility regimes; separate LONG/SHORT and 1m/5m metrics; intratrade peak-to-trough drawdown; realistic liquidation/depth/partial-fill treatment; and sustained background-feed testing.
- Until those blockers are cleared, treat this as an analysis and paper-trading system, not a real-trade-ready approval.

## Validation

GitHub Actions runs Android unit tests, assembles the debug APK, checks APK integrity and records SHA-256.

## Historical note — 2.9.4 adaptive short-term movement (superseded)

- Removed the fixed five-minute signal horizon and five-minute confirmation gate.
- Scans up to 500 ranked USDT-M perpetual contracts using one-minute technical bars as input only; the signal horizon is adaptive, not a fixed timer.
- Looks for directional momentum, EMA alignment, RSI slope, MACD momentum, relative volume, candle strength and short-range breakout structure.
- Requires technical capacity for at least 0.40% gross price movement; the displayed net estimate deducts the 0.15% round-trip fee and estimated slippage.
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
- Keeps the requested 0.40% minimum gross movement target and 0.15% complete round-trip fee model.


## 2.9.6 — adaptive movement and signal-flow simplification

- Removed the one-minute scanner dependency and retired the unused fixed five-minute engine. The scanner uses completed 3-minute source bars only; this is not a three-minute forecast horizon or time-based exit.
- Simplified confluence across EMA, RSI movement, MACD, short-range momentum, volume, candle structure and VWAP. Relative volume is a vote/bonus rather than a mandatory condition.
- Simplified the wrong-way veto: materially adverse momentum, confirmed EMA reversal or an extreme opposite rejection wick still blocks an entry, without demanding every recent bar to align.
- Verifies every preliminary candidate instead of only the top 20.
- Futures mark/index data is optional when fresh last price and executable bid/ask are available. Live quote freshness and direction checks remain.
- Removed the strict 1:1 net reward/risk veto that suppressed many 0.40% gross-target candidates. Structural stops and paper position-risk ceilings remain active.
- Preserved the requested 0.40% gross move target and 0.15% complete round-trip fee model; spread is bounded at 0.12%.


## 2.9.7 — fixed entry and movement-aware exit intelligence

- Live signal cards now show exactly one fixed, executable entry price. It is the verified bid/ask side plus residual entry slippage; duplicate reference, dip and confirmation prices have been removed from the signal model and UI.
- Exit target is derived from the movement-capacity estimate and nearby opposing swing structure, within the 0.40%–0.70% gross target band. The app reports net estimate separately after the configured complete round-trip fee and execution costs.
- Preserved the original seven directional checks (EMA, RSI, momentum, MACD, relative volume, candle strength/breakout and VWAP) and ATR-based structural stop.
- Added Wilder-smoothed ADX/+DI/-DI, Binance kline taker-buy volume pressure, relative ATR expansion and volume-confirmed breakout confluence as soft scoring inputs rather than mandatory filters.
- Fast-mover universe ranking now weights 24-hour move, 24-hour high/low range and quote turnover, while still scanning up to 500 eligible liquid USDT-M perpetual contracts.
- BTC 3-minute market regime is a small scoring context only; it never forbids a signal direction.
- A nearby opposing swing with insufficient room for the minimum gross target invalidates the setup. No alternate entry prices are proposed.
