# Active engine contract

- UI source: SPLED TRADING 3.6.7.
- Active strategy source: SPLED TRADING V2.9.0 from workflow run 46113030311 plus its final live-signal patch.
- Market: Binance USD-M Futures USDT perpetual contracts only.
- The 3.6.7 five-minute EMA/DMI/impulse/RSI7 engine, structural stop planner, reward/risk gates and order-book ranking do not drive signal decisions.
- V2.9 six-vote signal engine, top-500/top-250/top-7 scanner, original paper-exit policy and simplified backtest are retained.
- Legacy engine limitations are unchanged: no executed hard stop, no finite time stop, no daily-loss lockout, and read-only live execution.
- The 3.6.7 UI shell remains; signal cards show the legacy engine's fields in the new visual system.

USD-M data mapping: fapi.binance.com REST, /fapi/v1 endpoints, PERPETUAL + USDT margin/quote contract selection, and fstream.binance.com ticker stream.
