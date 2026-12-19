from pathlib import Path
p=Path(".work/source/app/src/main/java/com/spledtrading/app/MainActivity.kt")
s=p.read_text()
old='''    val mlSide: String, val mlConfidence: Double
)'''
new='''    val mlSide: String, val mlConfidence: Double,
    val pullbackEntry: Double = entry, val confirmationPrice: Double = entry,
    val rangeLow: Double = entry, val rangeHigh: Double = entry,
    val rangeHorizonMinutes: Int = 15
)'''
assert old in s
s=s.replace(old,new,1)
old='''        // Keep liquid, tradable volatility; avoid requiring a volume spike on every setup.
        if (volumeRatio < 0.65 || atrPct !in 0.10..4.5) return null'''
new='''        // Minimum activity gates requested for LIVE SIGNALS.
        if (volumeRatio < 1.50 || atrPct !in 0.80..4.5) return null'''
assert old in s
s=s.replace(old,new,1)
old='''        // V2.8: ATR-based protective stop sized for short-term volatility.
        // Clamp prevents microscopic stops and oversized risk on volatile pairs.
        val stopPct = (atrPct * 1.35).coerceIn(0.60, 1.50)
        val target = if (side == "LONG") last * 1.007 else last * .993
        val review = if (side == "LONG") last * (1.0 - stopPct / 100.0) else last * (1.0 + stopPct / 100.0)'''
new='''        // ATR-derived planning levels; estimates, not guaranteed support/resistance.
        val stopPct = (atrPct * 1.35).coerceIn(0.60, 1.50)
        val pullbackEntry = if (side == "LONG") last - atr * 0.35 else last + atr * 0.35
        val confirmationPrice = if (side == "LONG") pullbackEntry + atr * 0.12 else pullbackEntry - atr * 0.12
        val target = if (side == "LONG") last * 1.007 else last * .993
        val review = if (side == "LONG") last * (1.0 - stopPct / 100.0) else last * (1.0 + stopPct / 100.0)
        // Working zone: +/- one 15m ATR. Reassess after every newly closed 15m candle.
        val rangeLow = last - atr
        val rangeHigh = last + atr'''
assert old in s
s=s.replace(old,new,1)
old='''        return Signal(symbol, side, combinedScore, last, target, review, stopPct,
            "$mlText · votes $directionalVotes/6 · RSI ${"%.0f".format(rsi)} · volume ${"%.1f".format(volumeRatio)}x · ATR ${"%.2f".format(atrPct)}%",
            ml?.side ?: "UNAVAILABLE", ml?.confidence ?: 0.0)'''
new='''        return Signal(symbol, side, combinedScore, last, target, review, stopPct,
            "$mlText · votes $directionalVotes/6 · RSI ${"%.0f".format(rsi)} · volume ${"%.1f".format(volumeRatio)}x · ATR ${"%.2f".format(atrPct)}%",
            ml?.side ?: "UNAVAILABLE", ml?.confidence ?: 0.0,
            pullbackEntry, confirmationPrice, rangeLow, rangeHigh, 15)'''
assert old in s
s=s.replace(old,new,1)
old='''PremiumCard("LIVE SIGNALS", "Top-5 weighted ranking · ML class confidence is not win probability")'''
new='''PremiumCard("LIVE SIGNALS", "Technical-only ranking · ATR ≥ 0.8% · volume ≥ 1.5x · estimated range rechecked every 15m")'''
assert old in s
s=s.replace(old,new,1)
old='''            Row(Modifier.fillMaxWidth().padding(vertical = 5.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) { Text(signal.symbol, color = Color.White, fontWeight = FontWeight.Bold); Text(signal.reason, color = Muted, fontSize = 9.sp, maxLines = 2) }
                Column(horizontalAlignment = Alignment.End) { Text(signal.side, color = if (signal.side == "LONG") Green else Color(0xFFFF9C76), fontWeight = FontWeight.Bold); Text("${signal.score.toInt()}/99", color = Gold, fontSize = 10.sp) }
            }
            HorizontalDivider(color = Panel2)'''
new='''            Column(Modifier.fillMaxWidth().padding(vertical = 9.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) { Text(signal.symbol, color = Color.White, fontWeight = FontWeight.Bold); Text(signal.reason, color = Muted, fontSize = 9.sp, maxLines = 3) }
                    Column(horizontalAlignment = Alignment.End) { Text(signal.side, color = if (signal.side == "LONG") Green else Color(0xFFFF9C76), fontWeight = FontWeight.Bold); Text("${signal.score.toInt()}/99", color = Gold, fontSize = 10.sp) }
                }
                Text("EXPECTED ${signal.rangeHorizonMinutes}m WORKING RANGE", color = Gold, fontSize = 10.sp, fontWeight = FontWeight.Bold)
                Text("${price(signal.rangeLow)}  —  ${price(signal.rangeHigh)}", color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                Text("Reference ${price(signal.entry)} · Recheck after next 15m candle", color = Muted, fontSize = 9.sp)
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Column(Modifier.weight(1f)) { Text(if (signal.side == "LONG") "WAIT FOR DIP" else "WAIT FOR RISE", color = Gold, fontSize = 9.sp); Text(price(signal.pullbackEntry), color = Color.White, fontSize = 11.sp) }
                    Column(Modifier.weight(1f)) { Text(if (signal.side == "LONG") "CONFIRM ABOVE" else "CONFIRM BELOW", color = Green, fontSize = 9.sp); Text(price(signal.confirmationPrice), color = Color.White, fontSize = 11.sp) }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Column(Modifier.weight(1f)) { Text("TARGET EXIT", color = Green, fontSize = 9.sp); Text(price(signal.target), color = Color.White, fontSize = 11.sp) }
                    Column(Modifier.weight(1f)) { Text("INVALIDATION / STOP", color = Red, fontSize = 9.sp); Text(price(signal.stop), color = Color.White, fontSize = 11.sp) }
                }
                Text("Range estimate only · not a stability guarantee or win probability", color = Muted, fontSize = 8.sp)
            }
            HorizontalDivider(color = Panel2)'''
assert old in s
s=s.replace(old,new,1)
p.write_text(s)
print("Applied LIVE SIGNALS upgrade successfully")
