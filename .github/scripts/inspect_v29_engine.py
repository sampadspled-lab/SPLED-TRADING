#!/usr/bin/env python3
from pathlib import Path
import re
p = Path(".work/source/app/src/main/java/com/spledtrading/app/MainActivity.kt")
lines = p.read_text().splitlines()
print(f"MAINACTIVITY_LINES={len(lines)}")
patterns = re.compile(r"\\b(data class|sealed class|enum class|class |object |fun |suspend fun )|EMA|RSI|MACD|volume|score|vote|candidate|analy|signal|entry|stop|target|BTC|ATR", re.I)
matches = [(i + 1, line.rstrip()) for i, line in enumerate(lines) if patterns.search(line)]
for i, line in matches[:260]:
    print(f"{i}: {line[:240]}")
