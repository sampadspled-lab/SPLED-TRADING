# SPLED TRADING — Android 3.6.2

A technical-first Android companion for Binance USDⓈ-M perpetual futures analysis, paper trading and manual live-trade planning.

## Download

The installable Android APK is published in [GitHub Releases](https://github.com/sampadspled-lab/SPLED-TRADING/releases/tag/spled-v3.6.2). The same APK and SHA-256 checksum are attached to the successful [GitHub Actions run](https://github.com/sampadspled-lab/SPLED-TRADING/actions/runs/49207624277) as the artifact **SPLED-TRADING-3.6.2-APK**.

## Included analysis

- Discovers eligible USDT-M perpetual contracts and ranks up to 500; deep analysis is bounded to the top 250 candidates.
- Requires aligned 15m, 1h and 4h trend, Wilder ATR/ADX/DMI, MACD momentum, RSI regime, VWAP, confirmed HH/HL or LL/LH structure and a closed 5m trigger.
- Uses Binance USD-M public market data: Futures ticker, klines, book ticker, 100-level depth, premium/funding, open interest and all-market liquidation snapshots.
- Order-book checks include 5/10/20 bp depth imbalance, distance-weighted pressure, microprice edge, spread, displayed liquidity walls, two-snapshot liquidity stability and strictly advancing depth sequence IDs.
- Six closed 1m taker-flow candles provide a short CVD/delta context. Missing or stale inputs are not fabricated.
- Entry remains fixed to the scan-time executable quote; final validation rejects stale signals, excessive spread or more than 0.10% entry drift.
- Structural stop and nearby target are bounded by the empirical next-15m range and checked against estimated fees, slippage and net reward/risk.
- Paper wallet: ₹350,000. Manual live sizing guide: ₹12,000 risk capital, maximum 5x leverage. Paper risk, margin and holding-time limits are enforced.

## Important limitations

This is an analysis and paper-trading app, not an auto-execution bot. It does not submit exchange orders, place exchange-side stops, or automatically close live positions. The displayed score is a confluence/ranking score, not a win probability. No 95% or 99% win rate is claimed. The optional/legacy Spot ML trainer is not used by the Futures scanner; ML remains disabled until a separately validated USDT-M model exists.

The released APK is a debug-signed build for testing. Device/network behaviour and real manual fills still need to be checked on the target Android phone.

## Build

The workflow `.github/workflows/build-3.6.2.yml` validates the source archive, runs Android unit tests, assembles the debug APK, checks the APK checksum, uploads an Actions artifact and publishes the release asset.
