
from pathlib import Path

SOURCE = Path(".work/source/app/src/main/java/com/spledtrading/app/MainActivity.kt")
text = SOURCE.read_text(encoding="utf-8")

def replace_exact(old: str, new: str, label: str, count: int = 1) -> None:
    global text
    actual = text.count(old)
    if actual != count:
        raise SystemExit(f"Refusing non-#70 source: {label}: expected {count} match(es), found {actual}")
    text = text.replace(old, new, count)

# Preserve the #70 LIVE SIGNALS patch, but expose exactly one fixed entry:
# Signal.entry remains the original last-price reference. No pullback or
# confirmation entry is calculated, stored, displayed, or used for execution.
replace_exact(
'''    val mlSide: String, val mlConfidence: Double
)''',
'''    val mlSide: String, val mlConfidence: Double,
    val rangeLow: Double = entry, val rangeHigh: Double = entry,
    val rangeHorizonMinutes: Int = 15
)''',
"Signal fields"
)

replace_exact(
'''        // Keep liquid, tradable volatility; avoid requiring a volume spike on every setup.
        if (volumeRatio < 0.65 || atrPct !in 0.10..4.5) return null''',
'''        // Minimum activity gates from the V2.9.0 #70 LIVE SIGNALS patch.
        if (volumeRatio < 1.50 || atrPct !in 0.80..4.5) return null''',
"volume and ATR gates"
)

replace_exact(
'''        // V2.8: ATR-based protective stop sized for short-term volatility.
        // Clamp prevents microscopic stops and oversized risk on volatile pairs.
        val stopPct = (atrPct * 1.35).coerceIn(0.60, 1.50)
        val target = if (side == "LONG") last * 1.007 else last * .993
        val review = if (side == "LONG") last * (1.0 - stopPct / 100.0) else last * (1.0 + stopPct / 100.0)''',
'''        // ATR-derived planning levels from the V2.9.0 #70 LIVE SIGNALS patch.
        val stopPct = (atrPct * 1.35).coerceIn(0.60, 1.50)
        val target = if (side == "LONG") last * 1.007 else last * .993
        val review = if (side == "LONG") last * (1.0 - stopPct / 100.0) else last * (1.0 + stopPct / 100.0)
        // Working zone: +/- one 15m ATR. This is not an alternate entry.
        val rangeLow = last - atr
        val rangeHigh = last + atr''',
"ATR stop, target and working range"
)

replace_exact(
'''        return Signal(symbol, side, combinedScore, last, target, review, stopPct,
            "$mlText · votes $directionalVotes/6 · RSI ${"%.0f".format(rsi)} · volume ${"%.1f".format(volumeRatio)}x · ATR ${"%.2f".format(atrPct)}%",
            ml?.side ?: "UNAVAILABLE", ml?.confidence ?: 0.0)''',
'''        return Signal(symbol, side, combinedScore, last, target, review, stopPct,
            "$mlText · votes $directionalVotes/6 · RSI ${"%.0f".format(rsi)} · volume ${"%.1f".format(volumeRatio)}x · ATR ${"%.2f".format(atrPct)}%",
            ml?.side ?: "UNAVAILABLE", ml?.confidence ?: 0.0,
            rangeLow, rangeHigh, 15)''',
"signal construction"
)

replace_exact(
'''PremiumCard("LIVE SIGNALS", "Top-5 weighted ranking · ML class confidence is not win probability")''',
'''PremiumCard("LIVE SIGNALS", "ML-assisted ranking · ATR ≥ 0.8% · volume ≥ 1.5x · estimated range rechecked every 15m")''',
"LIVE SIGNALS description"
)

replace_exact(
'''            Row(Modifier.fillMaxWidth().padding(vertical = 5.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) { Text(signal.symbol, color = Color.White, fontWeight = FontWeight.Bold); Text(signal.reason, color = Muted, fontSize = 9.sp, maxLines = 2) }
                Column(horizontalAlignment = Alignment.End) { Text(signal.side, color = if (signal.side == "LONG") Green else Color(0xFFFF9C76), fontWeight = FontWeight.Bold); Text("${signal.score.toInt()}/99", color = Gold, fontSize = 10.sp) }
            }
            HorizontalDivider(color = Panel2)''',
'''            Column(Modifier.fillMaxWidth().padding(vertical = 9.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) { Text(signal.symbol, color = Color.White, fontWeight = FontWeight.Bold); Text(signal.reason, color = Muted, fontSize = 9.sp, maxLines = 3) }
                    Column(horizontalAlignment = Alignment.End) { Text(signal.side, color = if (signal.side == "LONG") Green else Color(0xFFFF9C76), fontWeight = FontWeight.Bold); Text("${signal.score.toInt()}/99", color = Gold, fontSize = 10.sp) }
                }
                Text("EXPECTED ${signal.rangeHorizonMinutes}m WORKING RANGE", color = Gold, fontSize = 10.sp, fontWeight = FontWeight.Bold)
                Text("${price(signal.rangeLow)}  —  ${price(signal.rangeHigh)}", color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                Text("FIXED ENTRY", color = Gold, fontSize = 9.sp)
                Text(price(signal.entry), color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Column(Modifier.weight(1f)) { Text("TARGET EXIT", color = Green, fontSize = 9.sp); Text(price(signal.target), color = Color.White, fontSize = 11.sp) }
                    Column(Modifier.weight(1f)) { Text("INVALIDATION / STOP", color = Red, fontSize = 9.sp); Text(price(signal.stop), color = Color.White, fontSize = 11.sp) }
                }
                Text("Range estimate only · not a stability guarantee or win probability", color = Muted, fontSize = 8.sp)
            }
            HorizontalDivider(color = Panel2)''',
"LIVE SIGNALS card"
)

if "pullbackEntry" in text or "confirmationPrice" in text or "WAIT FOR DIP" in text or "CONFIRM ABOVE" in text:
    raise SystemExit("Refusing build: more than one entry instruction remains.")

# Fixed entry must remain the original Signal.entry = last reference and
# PaperEngine must continue using s.entry with its existing slippage model.
if "Signal(symbol, side, combinedScore, last, target, review, stopPct" not in text:
    raise SystemExit("Fixed-entry invariant failed: Signal.entry is no longer the #70 last-price reference.")
if "val entry = if (s.side == \"LONG\") s.entry * (1.0 + slip) else s.entry * (1.0 - slip)" not in text:
    raise SystemExit("Fixed-entry invariant failed: original PaperEngine entry execution changed.")

SOURCE.write_text(text, encoding="utf-8")
print("PASS: Original #70 LIVE SIGNALS filters, ATR stop, target, scoring and display are applied.")
print("PASS: Exactly one fixed signal entry is displayed; no pullback or confirmation entry exists.")
print("PASS: Original PaperEngine entry + slippage calculation remains unchanged.")
