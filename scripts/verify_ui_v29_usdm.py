from pathlib import Path

root = Path(".work/new-ui")
main = root / "app/src/main/java/com/spledtrading/app/MainActivity.kt"
gradle = root / "app/build.gradle.kts"
s = main.read_text()
g = gradle.read_text()

checks = {
    "3.6.7 UI shell retained": (
        "private fun SpledApp(engine: PaperEngine)" in s
        and 'PageHeading("Markets"' in s
        and 'PremiumCard("USDT-M FUTURES SCANNER"' in s
    ),
    "V2.9 multi-timeframe engine active": (
        "buildV29Signal" in s
        and "interval=15m&limit=120" in s
        and "interval=1h&limit=70" in s
        and "interval=4h&limit=70" in s
    ),
    "V2.9 six-vote consensus active": (
        "longVotes >= 4" in s
        and "shortVotes >= 4" in s
        and "longVotes >= shortVotes + 2" in s
        and "shortVotes >= longVotes + 2" in s
    ),
    "Reference-run volume and ATR thresholds active": (
        "volumeRatio < 1.50" in s and "atrPct !in 0.80..4.5" in s
    ),
    "Legacy scanner limits retained": (
        ".take(500)" in s and "ranked.take(250)" in s and ".take(7)" in s
    ),
    "V2.9 paper engine retained": (
        "current.size >= 7" in s
        and "val exposure = 50_000.0" in s
        and "val stopHit = false" in s
        and "pullbackPct + 1e-9 >= 0.25" in s
        and "targetReached" in s
        and "MAX_HOLD_MS = Long.MAX_VALUE" in s
    ),
    "USD-M Futures public market data": (
        "https://fapi.binance.com" in s
        and "wss://fstream.binance.com/stream?streams=$streams" in s
        and "/fapi/v1/ticker/price" in s
        and 'contractType") == "PERPETUAL"' in s
    ),
    "New 3.6.7 decision engine not active": (
        "SignalEntryGuard.validate" not in s
        and "TechnicalConfluenceEngine.analyse" not in s
    ),
    "No Spot market transport remains": (
        "/api/v3/" not in s
        and "https://api.binance.com" not in s
        and "wss://stream.binance.com" not in s
    ),
    "Current app identity and UI version retained": (
        'applicationId = "com.spledtrading.app"' in g
        and 'versionName = "3.6.7"' in g
    ),
}

for name, passed in checks.items():
    print(("PASS" if passed else "FAIL") + ": " + name)
if not all(checks.values()):
    raise SystemExit("UI/engine/market transport integration validation failed")
