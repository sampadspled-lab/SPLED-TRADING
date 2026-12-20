# SPLED 3.6.7 — score-recovery research candidate

This archive intentionally preserves the **3.6.7 UI and Android project structure**, while restoring the 3.6.6 technical decision and trade-planning path:

- Primary direction: 15m EMA/DMI engine; 5m closed-candle impulse confirmation.
- 15m forecast and 15m structural target/stop planning.
- Original 3.6.6 score formula (base 68, same evidence components), not a cosmetic score boost.
- No ML/model inference added.
- Higher-timeframe context remains optional/score-aware; strong opposing context and integrity checks remain.
- Research branch sets the paper position maximum hold to 60 minutes for the current 60m audit. This is not a production merge.

The 3.6.7 layouts, screens, styles, resources and remaining Android UI code are retained. Only the technical engine, its planner API, the signal-builder function, their focused unit tests, and the research hold constant are changed.

## Why this candidate exists

3.6.7 changed the primary directional timeframe from 15m to 5m and changed the target horizon from one 15m candle to one 5m candle. It also changed the score formula base from 68 to 65. That is a material strategy change, not just a UI refresh.

## Validation

This is a research candidate, not a validated trading strategy. CI compilation/unit tests and historical replay are required. A successful Android build proves source/build integrity only; it does not prove target-hit accuracy, profitability, or live execution quality.

Production `main`, existing APK artifacts and existing releases are not changed by this branch.
