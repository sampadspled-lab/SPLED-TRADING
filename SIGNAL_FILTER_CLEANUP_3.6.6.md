# SPLED TRADING 3.6.6 — Ineffective Filter Removal Audit

## Removed or softened

| Prior condition/component | 3.6.6 treatment | Reason |
|---|---|---|
| 15m ATR minimum 0.45% | Removed; only invalid ATR and >3.00% extreme cap reject | Duplicate low-volatility veto alongside 5m impulse and net-target guard |
| 15m ADX >=14 | Ranking only | EMA/DMI direction plus closed 5m impulse already establish direction |
| VWAP displacement hard veto | Ranking only | Duplicated trend/extension checks and rejected continuation setups |
| Required 1h/4h history on every pair | Optional feeds | A higher-timeframe endpoint outage or stale frame must not erase a valid primary setup |
| 1m CVD REST requests | Removed | Extra per-symbol REST load; no verified incremental 5m accuracy evidence |
| Per-symbol premium/funding requests | Removed from candidate path | Adds API load while acting only as a weak score adjustment |
| OI-history requests | Removed | Not used as a directional predictor in this scanner |
| Liquidation websocket and pressure path | Removed | Not used as a reliable primary gate; extra connection lifecycle |
| 20-symbol order-book bootstrap | Top 5 only, 3.5s timeout | Book is ranking context; cannot delay or erase the whole scan |
| Final validation of only top 10 | Validate up to 20, publish at most 10 | Replacement candidates can pass when some top-ranked entries drift or widen |
| Spot-only dormant ML trainer | Excluded | No validated Futures-trained model exists |

## Retained protections

- Fresh closed 15m/5m data, primary EMA/DMI direction and user-requested completed 5m 0.50% directional movement trigger.
- Strong opposite 1h/4h trend veto only when fresh context is available; confirmed opposing BTC regime.
- Extreme RSI guard and 2.0 ATR EMA21 no-chase guard.
- Executable spread <=0.08%, immutable scan-time entry, <=0.10% executable drift, <=300s age.
- Structural SL, target/stop max 2 ATR, net reward >=0.40%, net R:R >=1.30 after costs.
- Paper/live position sizing, paper wallet and 15-minute maximum holding policy.

## Validation performed

- `kotlinc` compilation of the deterministic technical, book-intelligence and planning source files completed locally.
- Regression tests were updated for missing higher-timeframe context, low ATR with a qualifying 5m impulse and the 5-minute final validation window.
- Full Android Gradle/JUnit build must be confirmed by the repository CI workflow; this environment does not have Gradle/Android SDK configured.
- No live-market backtest, phone-network test or win-rate claim is made. Synthetic regression checks validate code paths only.