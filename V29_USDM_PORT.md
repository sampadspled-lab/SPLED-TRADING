# V2.9 technical foundation port — USDⓈ-M Futures

This branch is preparing an in-place port of the V2.9 source used by workflow run 46113030311.
The original source ZIP is preserved under `source/`; the existing 3.6.7 source is not used as the strategy base.

First stage: audit the original Kotlin implementation and identify the exact Spot-specific market-data and symbol-eligibility code before replacing it with Binance USDⓈ-M Futures equivalents. Preserve the original technical signal calculations (multi-timeframe EMA, MACD, RSI/divergence, ATR, relative volume, BTC regime, six-vote consensus, score/ranking and paper exit policy) unless a Futures contract/data difference requires a narrowly scoped adaptation.

No claim of build success or trading accuracy is made until the adapted app compiles and is tested.
