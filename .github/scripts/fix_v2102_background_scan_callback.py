from pathlib import Path

path = Path(".work/source/app/src/main/java/com/spledtrading/app/MainActivity.kt")
source = path.read_text(encoding="utf-8")

old_open = "val result = BinancePublic.scan { universe ->"
new_open = "val result = BinancePublic.scan(onUniverseReady = { universe ->"
old_close = """startTickerMonitor(universe.keys.toList())
                        }
                        // The ticker socket is already updating prices while deep analysis runs."""
new_close = """startTickerMonitor(universe.keys.toList())
                        })
                        // The ticker socket is already updating prices while deep analysis runs."""

if old_open in source and new_open not in source:
    if source.count(old_open) != 1:
        raise SystemExit(f"background scan call expected once, found {source.count(old_open)}")
    source = source.replace(old_open, new_open, 1)
elif new_open not in source:
    raise SystemExit("background scan call anchor missing")

if old_close in source:
    if source.count(old_close) != 1:
        raise SystemExit(f"background callback close expected once, found {source.count(old_close)}")
    source = source.replace(old_close, new_close, 1)
elif new_close not in source:
    raise SystemExit("background callback close anchor missing")

path.write_text(source, encoding="utf-8")
print("PASS: background scanner now binds the universe callback by name.")
