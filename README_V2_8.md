# SPLED TRADING V2.8.0

- Hybrid scalping exits: +0.70% favourable move activates trailing protection.
- Trailing pullback trigger: 0.25 percentage points from the best observed price.
- ATR-derived protective stop: 1.35 x ATR%, clamped to 0.60%-1.50%.
- Flexible holding: no fixed time-based exit; protective stop and hybrid exits remain active.
- Paper-only execution. No live orders or exchange credentials.
- Fee/slippage-aware estimated net P&L. Slippage is reflected in simulated fill prices; fees are charged separately.
- Existing limits retained: max 5 positions, ₹250 estimated risk/trade, ₹750 aggregate open risk, ₹1,000 daily loss limit.

Important: +0.70% is a price-move activation threshold, not guaranteed net profit. Actual outcomes depend on fees, spread, volatility, latency and fills. The stop is a paper-simulation control, not a guarantee of execution price.
