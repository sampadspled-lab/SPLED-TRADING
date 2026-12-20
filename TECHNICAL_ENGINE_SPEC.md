# SPLED TRADING V2.9.0 — USD-M Technical Engine Contract

## Direction and context

- Primary decision timeframe: 15-minute candles.
- EMA 9/21 alignment on 15m, 1h and 4h, MACD direction, RSI context/divergence and 24h movement contribute to the original six directional votes.
- ATR and relative volume remain data-quality gates and ranking context; their score bonuses are separately tested as an ablation.
- BTC 1h regime applies a ranking penalty to counter-trend candidates, not an automatic trade veto.

## Closed-bar and entry rules

- Only klines whose close time is strictly earlier than the Binance server-time snapshot may contribute to indicators, volume, pivots or higher-timeframe context.
- Entry uses a fresh per-symbol public ticker quote after candle analysis, not the previous 15m candle's close.
- Entry uses a fresh per-symbol public ticker quote after candle analysis, not the previous 15m candle's close.
- A signal is discarded when the structural stop exceeds 1.20%, the target is below 0.50%, ATR is below 0.80%, or relative volume is below 1.50x. These checks are repeated after modeled adverse entry slippage.

## Structural exits and paper accounting

- Stop-loss is derived from the latest confirmed 15m swing; its cushion is max(0.12 ATR, the 75th-percentile directional wick from the latest 20 completed 15m candles). Recent-bar extrema are the fallback.
- Hard eligibility: stop distance <=1.20% of entry, target distance >=0.50%, 15m ATR >=0.80% of last completed close, and latest completed 15m volume >=1.50x the preceding 20-bar average. Each is rechecked after modeled entry slippage.
- Volume ratio means the latest completed 15m base-asset volume divided by the mean volume of the preceding 20 completed 15m bars.
- Take-profit is the nearest opposing confirmed 15m swing, or an ATR/risk projection fallback when no opposing pivot exists.
- Entry, stop and target are frozen at signal time and enforced by the paper position manager.
- Planned stop-risk includes estimated stop-side slippage plus both entry and exit fees. It is an estimate, not a guaranteed maximum loss under gaps or outages.
- Manual live execution only; no exchange order placement. Seven virtual position slots.

Scores are heuristic ranking values, not calibrated probabilities. Replay uses completed 15m bars, fully completed 1h/4h candles, point-in-time pair eligibility, conservative stop-first handling when intrabar order is unknown, and a chronological holdout.
