from pathlib import Path

SOURCE = Path(".work/source/app/src/main/java/com/spledtrading/app/MainActivity.kt")
text = SOURCE.read_text(encoding="utf-8")


def replace_exact(old: str, new: str, label: str, count: int = 1) -> None:
    global text
    actual = text.count(old)
    if actual != count:
        raise SystemExit(f"Refusing unsafe USDM port: {label}: expected {count} match(es), found {actual}")
    text = text.replace(old, new)


# Keep the existing retry / timeout / HTTP behaviour; only point it at USD-M hosts.
replace_exact(
    'private val HOSTS = listOf("https://api.binance.com", "https://api1.binance.com", "https://api2.binance.com")',
    'private val HOSTS = listOf("https://fapi.binance.com")',
    "USD-M REST hosts",
)

# USD-M price ticker returns an array for all symbols when symbol is omitted.
# Filter locally to the existing tracked universe, preserving the public API and price-map shape.
old_prices = '''    suspend fun fetchPrices(symbols: List<String>): Map<String, Double> = withContext(Dispatchers.IO) {
        if (symbols.isEmpty()) return@withContext emptyMap()
        val encoded = JSONArray(symbols.distinct()).toString()
        val rows = JSONArray(get("/api/v3/ticker/price?symbols=${java.net.URLEncoder.encode(encoded, "UTF-8")}"))
        buildMap {
            for (i in 0 until rows.length()) {
                val row = rows.getJSONObject(i)
                val value = row.optDouble("price", Double.NaN)
                if (value.isFinite() && value > 0.0) put(row.getString("symbol"), value)
            }
        }
    }'''
new_prices = '''    suspend fun fetchPrices(symbols: List<String>): Map<String, Double> = withContext(Dispatchers.IO) {
        if (symbols.isEmpty()) return@withContext emptyMap()
        val wanted = symbols.distinct().toHashSet()
        val rows = JSONArray(get("/fapi/v1/ticker/price"))
        buildMap {
            for (i in 0 until rows.length()) {
                val row = rows.getJSONObject(i)
                val symbol = row.optString("symbol")
                val value = row.optDouble("price", Double.NaN)
                if (symbol in wanted && value.isFinite() && value > 0.0) put(symbol, value)
            }
        }
    }'''
replace_exact(old_prices, new_prices, "USD-M price ticker parser")

replace_exact(
    'wss://stream.binance.com:9443/stream?streams=$streams',
    'wss://fstream.binance.com/market/stream?streams=$streams',
    "USD-M combined market WebSocket route",
)

replace_exact("/api/v3/klines", "/fapi/v1/klines", "USD-M kline endpoints", count=6)
replace_exact("/api/v3/exchangeInfo", "/fapi/v1/exchangeInfo", "USD-M exchange metadata")
replace_exact("/api/v3/ticker/24hr", "/fapi/v1/ticker/24hr", "USD-M 24-hour ticker")

replace_exact(
    '''                s.optBoolean("isSpotTradingAllowed", false) &&
                s.optString("baseAsset") !in excludedAssets &&''',
    '''                s.optString("contractType") == "PERPETUAL" &&
                s.optString("baseAsset") !in excludedAssets &&''',
    "USDT-M perpetual contract eligibility",
)

replace_exact(
    'PremiumCard("LIVE MARKET CHART", "$symbol · Binance public Spot OHLC") {',
    'PremiumCard("LIVE MARKET CHART", "$symbol · Binance USDⓈ-M Futures OHLC") {',
    "chart market label",
)

# Verify the port is complete and no Spot endpoint or Spot-contract check remains.
for forbidden in ("/api/v3/", "https://api.binance.com", "https://api1.binance.com", "https://api2.binance.com", "wss://stream.binance.com", "isSpotTradingAllowed", "Spot OHLC"):
    if forbidden in text:
        raise SystemExit(f"Refusing incomplete USDM port: remaining Spot marker: {forbidden}")

required = (
    "https://fapi.binance.com",
    "/fapi/v1/exchangeInfo",
    "/fapi/v1/ticker/24hr",
    "/fapi/v1/ticker/price",
    "/fapi/v1/klines",
    "wss://fstream.binance.com/market/stream?streams=$streams",
    's.optString("contractType") == "PERPETUAL"',
    "Binance USDⓈ-M Futures OHLC",
)
for marker in required:
    if marker not in text:
        raise SystemExit(f"Refusing incomplete USDM port: expected marker missing: {marker}")

SOURCE.write_text(text, encoding="utf-8")
print("PASS: Spot market adapter converted to Binance USDⓈ-M Futures.")
print("PASS: Signal engine, ML model, PaperEngine, exit rules, fee model, layouts and app state were not edited by this patch.")
