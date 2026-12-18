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
print(f"MAIN_ACTIVITY={main} TOTAL_LINES={len(lines)}")
for lo, hi in [(150, 440), (465, 615), (730, 800), (1030, 1055)]:
    print(f"\n===== SOURCE LINES {lo}-{hi} =====")
    for i in range(lo-1, min(hi, len(lines))):
        print(f"{i+1}: {lines[i]}")
