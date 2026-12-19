# SPLED TRADING — 3.6.7 UI + V2.9.0 Engine on Binance USD-M Futures

Presentation layer: existing SPLED 3.6.7 Compose UI, navigation, dashboard pages, charts, visual components and card layout.

Active trading engine: V2.9.0 from original workflow run 46113030311, including the final live-signal patch. The newer 3.6.7 five-minute decision engine is not the active signal source.

Market transport only: Binance Spot REST/WebSocket is adapted to Binance USD-M Futures USDT perpetuals.

Active V2.9 logic: top-500 discovery, top-250 deep analysis, top-7 signals; 15m/1h/4h EMA 9/21, MACD 12/26/9, RSI 14 and divergence, ATR 14, relative 15m volume, BTC 1h EMA regime, six-vote consensus, final volume >=1.50x and ATR 0.80%-4.50% filters, pullback/confirmation and 15m working range.

Legacy paper engine: 350,000 USDT reference capital, fixed 50,000 USDT notional, seven slots, 0.075% Futures fee per side and 0.05% slippage assumption per side. Hybrid trailing exit retained. As in V2.9, displayed ATR stop is informational only; no hard stop execution, daily loss lockout or finite time stop. The legacy leverage selector does not change fixed-notional sizing.

Manual real mode is read-only; no exchange orders are placed. The embedded backtest is a simplified EMA/RSI replay, not full six-vote strategy validation. No profitability or accuracy claim is made.

See TECHNICAL_ENGINE_SPEC.md and docs/V29_TECHNICAL_INVENTORY.md.
