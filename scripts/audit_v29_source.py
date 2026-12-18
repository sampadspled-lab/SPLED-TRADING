from pathlib import Path
import re

root = Path(".work/source")
main = root / "app/src/main/java/com/spledtrading/app/MainActivity.kt"
if not main.exists():
    candidates = list(root.rglob("MainActivity.kt"))
    if not candidates:
        raise SystemExit("MainActivity.kt not found in V2.9 source archive")
    main = candidates[0]
lines = main.read_text(errors="replace").splitlines()
patterns = re.compile(r"binance|api/v3|exchangeInfo|ticker/24hr|klines|stream\.binance|isSpotTradingAllowed|quoteVolume|volumeRatio|atrPct|ATR|rsi|MACD|EMA|directionalVotes|BTCUSDT|WebSocket|MAX_HOLD|targetReached|stopHit|PaperEngine|class Signal|data class Signal", re.I)
hits = [i for i, line in enumerate(lines) if patterns.search(line)]
print(f"MAIN_ACTIVITY={main} TOTAL_LINES={len(lines)} MATCHED_LINES={len(hits)}")
shown=set()
for i in hits:
    lo=max(0,i-2); hi=min(len(lines),i+3)
    if any(x in shown for x in range(lo,hi)): continue
    print(f"--- MainActivity.kt lines {lo+1}-{hi} ---")
    for j in range(lo,hi):
        shown.add(j); print(f"{j+1}: {lines[j]}")
