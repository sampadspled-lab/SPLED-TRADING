
from pathlib import Path

SOURCE = Path(".work/source/app/src/main/java/com/spledtrading/app/MainActivity.kt")
text = SOURCE.read_text(encoding="utf-8")

def replace_exact(old: str, new: str, label: str, count: int = 1) -> None:
    global text
    actual = text.count(old)
    if actual != count:
        raise SystemExit(f"Refusing unsafe USD-M conversion: {label}: expected {count} match(es), found {actual}")
    text = text.replace(old, new, count)

# Exchange adapter conversion only. Technical logic, scanner ranking,
# timeframes, filters, score, target, stop and PaperEngine remain untouched.
replace_exact(
    'private val HOSTS = listOf("https://api.binance.com", "https://api1.binance.com", "https://api2.binance.com")',
    'private val HOSTS = listOf("https://fapi.binance.com")',
    "USD-M REST host"
)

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
    "wss://stream.binance.com:9443/stream?streams=$streams",
    "wss://fstream.binance.com/stream?streams=$streams",
    "USD-M combined ticker WebSocket"
)

replace_exact("/api/v3/klines", "/fapi/v1/klines", "USD-M kline endpoints", count=6)
replace_exact("/api/v3/exchangeInfo", "/fapi/v1/exchangeInfo", "USD-M exchange metadata")
replace_exact("/api/v3/ticker/24hr", "/fapi/v1/ticker/24hr", "USD-M 24-hour ticker")

replace_exact(
'''                s.optBoolean("isSpotTradingAllowed", false) &&
                s.optString("baseAsset") !in excludedAssets &&''',
'''                s.optString("contractType") == "PERPETUAL" &&
                s.optString("baseAsset") !in excludedAssets &&''',
    "USDT-M perpetual eligibility"
)

replace_exact("Spot OHLC", "USDⓈ-M Futures OHLC", "chart market label")

for forbidden in (
    "/api/v3/",
    "https://api.binance.com",
    "https://api1.binance.com",
    "https://api2.binance.com",
    "wss://stream.binance.com",
    "isSpotTradingAllowed",
    "Spot OHLC"
):
    if forbidden in text:
        raise SystemExit(f"Refusing incomplete USD-M conversion: remaining Spot marker {forbidden}")

required = (
    "https://fapi.binance.com",
    "/fapi/v1/exchangeInfo",
    "/fapi/v1/ticker/24hr",
    "/fapi/v1/ticker/price",
    "/fapi/v1/klines",
    "wss://fstream.binance.com/stream?streams=$streams",
    's.optString("contractType") == "PERPETUAL"',
    "USDⓈ-M Futures OHLC"
)
for marker in required:
    if marker not in text:
        raise SystemExit(f"Refusing incomplete USD-M conversion: expected marker missing: {marker}")

# Explicitly verify that the existing signal entry remains the only entry
# reference and that no extra entry-calculation fields were introduced.
if "pullbackEntry" in text or "confirmationPrice" in text:
    raise SystemExit("Refusing USD-M build: alternate entry fields detected.")
if "Signal(symbol, side, combinedScore, last, target, review, stopPct" not in text:
    raise SystemExit("Refusing USD-M build: fixed #70 entry reference was changed.")
if 'val entry = if (s.side == "LONG") s.entry * (1.0 + slip) else s.entry * (1.0 - slip)' not in text:
    raise SystemExit("Refusing USD-M build: original fixed-entry PaperEngine was changed.")

SOURCE.write_text(text, encoding="utf-8")
print("PASS: Binance Spot REST and WebSocket adapters converted to USD-M Futures.")
print("PASS: Only TRADING USDT perpetual contracts qualify.")
print("PASS: Original #70 signal logic, scanner, entry, target, stop, PaperEngine and costs remain unchanged.")
