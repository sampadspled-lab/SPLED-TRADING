#!/usr/bin/env python3
from pathlib import Path
p = Path(".work/source/app/src/main/java/com/spledtrading/app/MainActivity.kt")
lines = p.read_text().splitlines()
print(f"MAINACTIVITY_LINES={len(lines)}")
for start, end, title in [
    (160, 280, "BUILTIN_BACKTEST_AND_DATA_TYPES"),
    (460, 510, "INDICATOR_HELPERS"),
    (200, 280, "BACKTEST_SCAN_CONTEXT"),
]:
    print(f"\\n===== {title} lines {start+1}-{end} =====")
    for i in range(start, min(end, len(lines))):
        print(f"{i+1}: {lines[i]}")
