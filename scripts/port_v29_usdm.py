from pathlib import Path
import re

root = Path(".work/source")
main = root / "app/src/main/java/com/spledtrading/app/MainActivity.kt"
if not main.exists():
    raise SystemExit("V2.9 MainActivity.kt not found")

s = main.read_text()
def replace_once(old, new, label):
    global s
    n = s.count(old)
    if n != 1:
        raise SystemExit(f"{label}: expected exactly one match, found {n}")
    s = s.replace(old, new, 1)
    print(f"PATCHED {label}")

replace_once(
    'private val HOSTS = listOf("https://api.binance.com", "https://api1.binance.com", "https://api2.binance.com")',
    'private val HOSTS = listOf("https://fapi.binance.com", "https://fapi1.binance.com", "https://fapi2.binance.com", "https://fapi3.binance.com")',
    "USD-M REST hosts"
)
# All original Spot REST routes have direct USD-M Futures equivalents for these public endpoints.
s = s.replace("/api/v3/", "/fapi/v1/")
print("PATCHED Spot REST route family -> USD-M Futures")

replace_once(
    's.optBoolean("isSpotTradingAllowed", false)',
    's.optString("contractType") == "PERPETUAL"',
    "perpetual contract eligibility"
)
replace_once(
    'wss://stream.binance.com:9443/stream?streams=$streams',
    'wss://fstream.binance.com/stream?streams=$streams',
    "USD-M Futures ticker WebSocket"
)
# USD-M ticker/price does not support Spot's symbols= array parameter. Fetch the public
# Futures ticker list once, then keep only the requested symbols.
pattern = re.compile(r'    suspend fun fetchPrices\(symbols: List<String>\): Map<String, Double> = withContext\(Dispatchers.IO\) \{.*?\n    \}\n', re.S)
replacement = '''    suspend fun fetchPrices(symbols: List<String>): Map<String, Double> = withContext(Dispatchers.IO) {
        if (symbols.isEmpty()) return@withContext emptyMap()
        val wanted = symbols.toSet()
        val rows = JSONArray(get("/fapi/v1/ticker/price"))
        buildMap {
            for (i in 0 until rows.length()) {
                val row = rows.getJSONObject(i)
                val symbol = row.optString("symbol")
                val value = row.optDouble("price", Double.NaN)
                if (symbol in wanted && value.isFinite() && value > 0.0) put(symbol, value)
            }
        }
    }
'''
s, n = pattern.subn(replacement, s, count=1)
if n != 1:
    raise SystemExit(f"Futures fetchPrices replacement expected one function, found {n}")
print("PATCHED USD-M ticker price retrieval")
# Volume/ATR gates and pullback/range signal fields are applied by
# scripts/upgrade_live_signals.py before this Futures transport port.
replace_once(
    'val fee = .001',
    'val fee = .00075',
    "Futures paper fee rate 0.075% per side"
)
replace_once(
    'val collateral = exposure',
    'val collateral = exposure / leverage.coerceAtLeast(1)',
    "Futures leveraged collateral calculation"
)
replace_once(
    'Binance public Spot OHLC',
    'Binance USD-M Futures OHLC',
    "Futures chart label"
)

# Guard against accidental drift in the strategy foundation.
required = [
    'interval=15m&limit=120', 'interval=1h&limit=70', 'interval=4h&limit=70',
    'volumeRatio < 1.50', 'atrPct !in 0.80..4.5',
    'longVotes >= 4', 'shortVotes >= 4', 'directionalVotes * 6.0',
    'BTC counter-trend (-7)', 'take(500)', 'ranked.take(250)', 'take(7)',
    'volumeRatio < 1.50', 'atrPct !in 0.80..4.5',
    'val pullbackEntry =', 'val confirmationPrice =',
    'val rangeLow = last - atr', 'val rangeHigh = last + atr',
    'rangeHorizonMinutes', 'EXPECTED'
]
missing = [x for x in required if x not in s]
if missing:
    raise SystemExit("Original V2.9 technical foundation changed unexpectedly: " + ", ".join(missing))
if "/api/v3/" in s or "https://api.binance.com" in s or "wss://stream.binance.com" in s:
    raise SystemExit("Spot endpoint/host remnants remain in MainActivity.kt")
main.write_text(s)
print("PASS: V2.9 technical logic preserved; Spot market transport replaced with USD-M Futures.")
