#!/usr/bin/env python3
from pathlib import Path
p = Path(".work/source/app/src/main/java/com/spledtrading/app/MainActivity.kt")
lines = p.read_text().splitlines()
print(f"MAINACTIVITY_LINES={len(lines)}")
for start, end, title in [(275, 465, "SCANNER_AND_SIGNAL_CORE"), (545, 625, "PAPER_ENTRY_AND_EXIT_CORE"), (675, 705, "SERVICE_SCAN_LOOP")]:
    print(f"\\n===== {title} lines {start+1}-{end} =====")
    for i in range(start, min(end, len(lines))):
        print(f"{i+1}: {lines[i]}")
