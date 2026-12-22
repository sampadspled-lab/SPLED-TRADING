from pathlib import Path

path = Path(".work/source/app/src/main/java/com/spledtrading/app/MainActivity.kt")
source = path.read_text(encoding="utf-8")
old = '''    var livePrices by remember { mutableStateOf(emptyMap<String, Double>()) }
    var tickerState by remember { mutableStateOf("Ticker waiting for scan") }
'''
new = '''    var livePrices by remember { mutableStateOf(emptyMap<String, Double>()) }
    var livePriceTimes by remember { mutableStateOf(emptyMap<String, Long>()) }
    var tickerState by remember { mutableStateOf("Ticker waiting for scan") }
'''
if new in source:
    print("PASS: per-symbol Compose freshness state already exists")
elif source.count(old) == 1:
    path.write_text(source.replace(old, new, 1), encoding="utf-8")
    print("PASS: added per-symbol Compose freshness state")
else:
    raise SystemExit(f"expected one Compose state anchor, found {source.count(old)}")
