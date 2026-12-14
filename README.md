# SPLED TRADING 3.6.5 — Signal Availability & Gate Diagnostics

This is the existing SPLED TRADING Android app (`com.spledtrading.app`), upgraded in place from 3.6.4. Version code 32.

## Why the previous build often showed zero signals

The previous candidate pipeline stacked multiple hard filters:

- 15m ATR had to be at least 0.80%.
- 15m, 1h **and** 4h trends had to agree perfectly.
- BTC 15m/1h/4h regime had to be known and non-conflicting; `MIXED` and `UNKNOWN` blocked every candidate.
- MACD histogram had to strengthen by at least 70% relative to the previous bar.
- RSI bands, high relative-volume thresholds, full HH/HL or LL/LH structure, VWAP side, a breakout/reclaim candle and a tight anti-extension check all had to pass.
- Balanced order books were rejected because weighted imbalance had to be positively biased by at least 2.5% in the trade direction.
- Six-minute taker-volume delta also needed at least 8% directional bias.
- Missing OI/funding context and mixed liquidation prints could remove otherwise technically valid setups.

Several of these conditions are useful as ranking/context signals, but they should not all be mandatory vetoes. Their combined effect can make the scanner practically silent.

## 3.6.5 candidate pipeline

- The hard volatility floor is now 15m ATR 0.45% (maximum 3.00%). A completed 5m candle must still show at least 0.50% high-low range, directional close location and a minimum body/volume filter.
- 15m and 1h trend alignment remains mandatory. A strongly opposing 4h trend (ADX >= 26) remains a veto; neutral or weakly opposing 4h context is retained with a score penalty.
- A confirmed opposing BTC BULL/BEAR regime remains a veto. BTC `MIXED`, `SIDEWAYS` or `UNKNOWN` is context with a score penalty, not a blanket veto on every altcoin.
- RSI windows widened modestly; MACD requires directional sign continuity rather than a mandatory 70% acceleration; volume thresholds were made less brittle.
- Confirmed HH+HL / LL+LH remains strongest, while one-sided confirmed structure is retained as lower-quality evidence.
- VWAP is a context band: a material move against VWAP rejects, but a small ATR-normalised offset does not.
- Balanced order books are allowed. Only materially opposing weighted pressure, depth imbalance, microprice, stale/gapped sequence, excessive spread or unstable liquidity vetoes.
- 6m taker CVD is a veto only when materially opposed; mildly neutral flow is common and is used as context.
- Funding/OI are context when temporarily unavailable. Clearly crowded funding can still veto; OI expansion is positive context. Missing OI no longer blocks every candidate.
- Mixed liquidation prints are displayed as context; only clearly opposing material liquidation pressure vetoes.
- The 0.40% minimum net target, 1.30 minimum net reward/risk, fee/slippage accounting, immutable scan-time entry and final no-chase quote guard remain.

## Rejection diagnostics

Every first-stage candidate now returns a precise rejection reason (e.g. `15m and 1h trend conflict`, `5m impulse below 0.50%`, `no confirmed resistance`, or `target/stop cannot satisfy net RR`). The Markets page groups these under **REJECTION DIAGNOSTICS**, so zero signals are explained by counts instead of a generic technical-gate label.

The scanner final-validates up to twenty ranked technical candidates to publish up to ten fully validated signals. The score remains a confluence rank, not a win probability. The goal is to restore qualified opportunity flow without inventing signals or weakening data-integrity, spread, entry-drift, order-book sequence, stop-loss or net-expectancy protections.

## Boundaries

- USDⓈ-M public market data only; live exchange orders are not placed.
- Paper trading and manual live-trade guidance only.
- Device/network-specific Binance access cannot be guaranteed from CI.
- APK is debug-signed for device testing, not Play Store production.