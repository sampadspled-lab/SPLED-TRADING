# SPLED TRADING 3.6.7 — Next-5m Signal Engine Contract

## Primary directional decision

- A candidate requires at least 55 valid, closed 5m OHLCV candles.
- The primary side is established on 5m using EMA9/21/50 ordering, price relative to EMA21 and Wilder DMI directional dominance. ADX strength ranks the setup; it is not a separate low-threshold veto.
- The completed 5m trigger requires a directional candle, at least 0.40% high-low range, body/range >=0.30, close location >=0.62 LONG / <=0.38 SHORT and no more than 2 ATR extension from EMA9.
- 5m ATR must be valid and <=3.00% of price. A 2.0 ATR EMA21 no-chase guard remains.

## RSI short-horizon intelligence

- 5m RSI(7) is the fast momentum/timing signal.
- 5m RSI(14) is the momentum regime baseline.
- RSI(7) slope versus the prior closed 5m bar measures acceleration/deceleration.
- Optional 15m RSI(14) is context only.
- RSI alignment changes ranking; paired extreme exhaustion and strong opposing RSI momentum protect against late/counter-direction entries. RSI alone never creates a trade.

## Context and confluence

- 15m, 1h and 4h candles are optional context when fresh and valid. A strongly opposing 15m ADX >=32 or 1h/4h ADX >=28 vetoes; missing context is unavailable, not fabricated.
- BTC regime uses 5m/15m/1h directions. Only a confirmed fully aligned opposing regime vetoes; mixed/unknown context is penalised rather than treated as certainty.
- 5m MACD, relative volume, VWAP, confirmed swing structure and liquidity sweep inform ranking. A sequence-synchronized order book is optional ranking context only.

## Next-5m forecast and execution guards

- The empirical next-5m range boundary blends the median true range of the latest 8 closed 5m candles with the 80th percentile over up to 30 closed 5m candles. This is a range estimate, not a probability or guarantee.
- The target is the nearer opposing 5m swing/liquidity level capped by the next-5m range boundary.
- The stop is based on the protected 5m swing with a 0.15 ATR buffer; structural risk and reward are each bounded by 2 ATR.
- Spread <=0.08%; final entry drift <=0.10%; signal age <=300s; original scan-time entry/target/stop stay immutable.
- Round-trip fee/slippage/spread is deducted before the 0.40% minimum net-reward and 1.30 net reward/risk checks.
- Manual live execution only; no exchange order placement. Maximum holding policy remains 15 minutes.

Confluence scores are heuristic ranking scores, not calibrated probabilities. Synthetic tests and Android CI do not prove live-market win rate or forward accuracy.
