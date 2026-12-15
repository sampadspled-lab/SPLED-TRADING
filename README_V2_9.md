# SPLED TRADING 2.9.1 — USDⓈ-M Futures

- Market: Binance USDⓈ-M USDT-margined perpetual contracts only.
- Scanner: up to 500 liquid eligible perpetuals discovered; up to 250 receive 15m/1h/4h analysis.
- Contract eligibility: TRADING + PERPETUAL + quoteAsset USDT + marginAsset USDT.
- Run-461 technical score engine preserved: indicators, votes, volume/ATR gates, score weights, BTC regime penalty, direction and planning formulas are unchanged.
- Futures candles and contract ticker feed signal calculation and live last-price reference. Signal entry remains immutable after generation.
- Futures mark-price stream values open paper positions and monitors protective-stop boundaries.
- Funding rate, mark/index premium, 15m open-interest change and taker buy/sell ratio are surfaced as context only; they do not affect signal score yet.
- A Spot-trained ML model is rejected. CI retrains the same 8-feature model on 90 days of closed USDⓈ-M 15m candles with chronological holdout. ML is disabled if Futures provenance is missing or balanced accuracy is below 40%.
- Maximum 5 virtual positions; USD 50,000 notional cap per slot; 0.5% per-trade risk and 2% aggregate open-risk ceilings relative to the simulated USD 350,000 wallet.
- Paper P&L uses mark price. Funding is displayed but not charged yet.
- No leverage/margin-tier/liquidation simulation; no real orders or API credentials.
- No daily loss lockout or fixed holding-time exit is active.

Accuracy note: Futures-specific data improves market alignment but does not, by itself, prove improved prediction accuracy. The unchanged technical engine and new Futures model require out-of-sample Futures walk-forward evaluation and forward paper-trading.
