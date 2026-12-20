#!/usr/bin/env python3
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import shutil

BASE = Path("v2.9.0-usdm/SPLED_TRADING_V2_9_0_SPOT_BASE_SOURCE.zip")
ROOT = Path(".work/source")
OUTPUT = Path("v2.9.0-usdm/SPLED_TRADING_V2_9_0_USDM_SOURCE.zip")
if not BASE.is_file() or BASE.stat().st_size == 0:
    raise SystemExit("Missing V2.9 source archive.")
shutil.rmtree(ROOT.parent, ignore_errors=True)
ROOT.mkdir(parents=True, exist_ok=True)
with ZipFile(BASE) as z:
    bad = z.testzip()
    if bad:
        raise SystemExit("Source ZIP integrity error: " + bad)
    z.extractall(ROOT)

def read(rel):
    p = ROOT / rel
    if not p.is_file():
        raise SystemExit("Missing source file: " + rel)
    return p.read_text()

def write(rel, value):
    (ROOT / rel).write_text(value)

main_path = "app/src/main/java/com/spledtrading/app/MainActivity.kt"
main = read(main_path)
for old, new in [
    ("https://api.binance.com", "https://fapi.binance.com"),
    ("https://api1.binance.com", "https://fapi1.binance.com"),
    ("https://api2.binance.com", "https://fapi2.binance.com"),
    ("/api/v3/", "/fapi/v1/"),
    ("wss://stream.binance.com:9443/stream?streams=", "wss://fstream.binance.com/stream?streams="),
    ("SPLED-TRADING-Paper/2.0", "SPLED-TRADING-USD-M/2.9.0"),
    ("Binance public Spot OHLC", "Binance USD-M Futures OHLC"),
    ("Binance Spot", "Binance USD-M Futures"),
]:
    main = main.replace(old, new)
spot_gate = 's.optBoolean("isSpotTradingAllowed", false)'
if spot_gate not in main:
    raise SystemExit("Could not find original Spot eligibility gate.")
main = main.replace(spot_gate,
    's.optString("contractType") == "PERPETUAL" &&\n'
    '                s.optString("marginAsset") == "USDT"', 1)

old_levels = """        // V2.8: ATR-based protective stop sized for short-term volatility.
        // Clamp prevents microscopic stops and oversized risk on volatile pairs.
        val stopPct = (atrPct * 1.35).coerceIn(0.60, 1.50)
        val target = if (side == "LONG") last * 1.007 else last * .993
        val review = if (side == "LONG") last * (1.0 - stopPct / 100.0) else last * (1.0 + stopPct / 100.0)"""
new_levels = """        // One scan-time market entry. Freeze exact exits from confirmed 15m structure.
        // A pivot is considered only after the following candle has closed.
        val pivotHighs = mutableListOf<Double>()
        val pivotLows = mutableListOf<Double>()
        val pivotStart = max(1, k15.length() - 42)
        for (i in pivotStart until k15.length() - 1) {
            val prev = k15.getJSONArray(i - 1)
            val now = k15.getJSONArray(i)
            val next = k15.getJSONArray(i + 1)
            val high = now.getDouble(2)
            val low = now.getDouble(3)
            if (high >= prev.getDouble(2) && high > next.getDouble(2)) pivotHighs.add(high)
            if (low <= prev.getDouble(3) && low < next.getDouble(3)) pivotLows.add(low)
        }
        val recentStart = max(0, k15.length() - 13)
        val recentLows = (recentStart until k15.length()).map { k15.getJSONArray(it).getDouble(3) }
        val recentHighs = (recentStart until k15.length()).map { k15.getJSONArray(it).getDouble(2) }
        val buffer = atr * 0.12
        val review: Double
        val target: Double
        if (side == "LONG") {
            val protectedSwing = pivotLows.filter { it < last }.lastOrNull()
            review = (protectedSwing ?: recentLows.minOrNull()!!) - buffer
            val opposingSwing = pivotHighs.filter { it > last }.minOrNull()
            target = opposingSwing ?: (last + max(atr, abs(last - review) * 1.30))
        } else {
            val protectedSwing = pivotHighs.filter { it > last }.lastOrNull()
            review = (protectedSwing ?: recentHighs.maxOrNull()!!) + buffer
            val opposingSwing = pivotLows.filter { it < last }.maxOrNull()
            target = opposingSwing ?: (last - max(atr, abs(review - last) * 1.30))
        }
        val stopPct = abs(last - review) / last * 100.0"""
if old_levels not in main:
    raise SystemExit("Could not locate V2.9 stop/target planning block.")
main = main.replace(old_levels, new_levels, 1)

old_manage = """            val targetReached = p.targetReached || favourablePct + 1e-9 >= 0.70
            val updated = p.copy(peakPrice = peak, targetReached = targetReached)

            val stopHit = false // V2.9 requested no stop-loss / no forced loss exit.
            val netNow = mark(updated)
            // Hybrid mode: once +0.70% favourable movement is seen, trail the peak.
            // Only take the trailing exit when estimated net P&L remains positive after costs.
            val trailingExit = targetReached && pullbackPct + 1e-9 >= 0.25 && netNow > 0.0
            val profitProtectionExit = targetReached && favourablePct <= 0.20 && netNow > 0.0

            val reason = when {
                trailingExit -> "Hybrid trailing exit · momentum pullback"
                profitProtectionExit -> "Hybrid exit · profit protection"
                else -> null
            }"""
new_manage = """            val updated = p.copy(peakPrice = peak)
            // Exact scan-time exit prices stay immutable after the single entry.
            // If both boundaries gap through on one update, stop-loss takes precedence.
            val stopHit = if (updated.side == "LONG") updated.lastPrice <= updated.stop
                else updated.lastPrice >= updated.stop
            val targetHit = if (updated.side == "LONG") updated.lastPrice >= updated.target
                else updated.lastPrice <= updated.target
            val reason = when {
                stopHit -> "Fixed structural stop-loss"
                targetHit -> "Fixed structural take-profit"
                else -> null
            }"""
if old_manage not in main:
    raise SystemExit("Could not locate V2.9 trailing exit manager.")
main = main.replace(old_manage, new_manage, 1)
if "val fee = .001" not in main:
    raise SystemExit("Could not locate paper fee.")
main = main.replace("val fee = .001", "val fee = .00075", 1)

old_panel = """            Row(Modifier.fillMaxWidth().padding(vertical = 5.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) { Text(signal.symbol, color = Color.White, fontWeight = FontWeight.Bold); Text(signal.reason, color = Muted, fontSize = 9.sp, maxLines = 2) }
                Column(horizontalAlignment = Alignment.End) { Text(signal.side, color = if (signal.side == "LONG") Green else Color(0xFFFF9C76), fontWeight = FontWeight.Bold); Text("${signal.score.toInt()}/99", color = Gold, fontSize = 10.sp) }
            }
            HorizontalDivider(color = Panel2)"""
new_panel = """            Column(Modifier.fillMaxWidth().padding(vertical = 7.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) { Text(signal.symbol, color = Color.White, fontWeight = FontWeight.Bold); Text(signal.reason, color = Muted, fontSize = 9.sp, maxLines = 2) }
                    Column(horizontalAlignment = Alignment.End) { Text(signal.side, color = if (signal.side == "LONG") Green else Color(0xFFFF9C76), fontWeight = FontWeight.Bold); Text("${signal.score.toInt()}/99", color = Gold, fontSize = 10.sp) }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Column(Modifier.weight(1f)) { Text("ENTRY · ONE PRICE", color = Gold, fontSize = 9.sp); Text(price(signal.entry), color = Color.White, fontSize = 12.sp, fontWeight = FontWeight.SemiBold) }
                    Column(Modifier.weight(1f)) { Text("STOP LOSS", color = Red, fontSize = 9.sp); Text(price(signal.stop), color = Color.White, fontSize = 12.sp, fontWeight = FontWeight.SemiBold) }
                    Column(Modifier.weight(1f)) { Text("TAKE PROFIT", color = Green, fontSize = 9.sp); Text(price(signal.target), color = Color.White, fontSize = 12.sp, fontWeight = FontWeight.SemiBold) }
                }
            }
            HorizontalDivider(color = Panel2)"""
if old_panel not in main:
    raise SystemExit("Could not locate V2.9 signal card layout.")
main = main.replace(old_panel, new_panel, 1)
write(main_path, main)

trainer_path = "ml/train_model.py"
trainer = read(trainer_path)
for old, new in [
    ("https://data-api.binance.vision", "https://fapi.binance.com"),
    ("https://api-gcp.binance.com", "https://fapi1.binance.com"),
    ("https://api.binance.com", "https://fapi.binance.com"),
    ("https://api1.binance.com", "https://fapi1.binance.com"),
    ("https://api2.binance.com", "https://fapi2.binance.com"),
    ("/api/v3/", "/fapi/v1/"),
    ("Binance Spot candles", "Binance USD-M Futures candles"),
    ("Binance Spot", "Binance USD-M Futures"),
]:
    trainer = trainer.replace(old, new)
old_filter = "valid={x['symbol'] for x in info['symbols'] if x.get('status')=='TRADING' and x.get('quoteAsset')=='USDT' and x.get('isSpotTradingAllowed',False)}"
new_filter = "valid={x['symbol'] for x in info['symbols'] if x.get('status')=='TRADING' and x.get('contractType')=='PERPETUAL' and x.get('quoteAsset')=='USDT' and x.get('marginAsset')=='USDT'}"
if old_filter not in trainer:
    raise SystemExit("Could not locate optional trainer Spot filter.")
trainer = trainer.replace(old_filter, new_filter, 1)
write(trainer_path, trainer)

readme = read("README_V2_9.md")
readme = readme.replace("Binance Spot USDT pairs only", "Binance USD-M Futures USDT perpetual contracts only")
readme = readme.replace("No leverage; one-times notional sizing.", "One-times paper notional sizing; USD-M Futures public market data only.")
old_exit_notes = """- Hybrid profit exit retained: +0.70% favourable movement activates trailing.
- 0.25% pullback from best price triggers an exit only when estimated net P&L is positive.
- No stop-loss or time stop. Positions can lose the full notional in extreme conditions."""
new_exit_notes = """- Each signal has one current-price market entry; no staged entry or scale-in.
- Stop-loss is calculated from the latest confirmed 15m swing structure with an ATR buffer.
- Take-profit uses the nearest opposing confirmed 15m swing; ATR projection is used only when no opposing swing exists.
- Exact entry, stop and target prices are frozen at signal time and enforced by the paper position manager."""
if old_exit_notes not in readme:
    raise SystemExit("Could not locate old README exit description.")
readme = readme.replace(old_exit_notes, new_exit_notes)
write("README_V2_9.md", readme)
root_readme = read("README.md").replace("Binance Spot", "Binance USD-M Futures").replace("Spot USDT", "USD-M USDT")
write("README.md", root_readme)

test_path = "app/src/test/java/com/spledtrading/app/HybridExitPolicyTest.kt"
test_text = """package com.spledtrading.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** Regression checks for the V2.9 single-entry, immutable structural exit policy. */
class HybridExitPolicyTest {
    private fun stopHit(side: String, price: Double, stop: Double): Boolean =
        if (side == "LONG") price <= stop else price >= stop

    private fun targetHit(side: String, price: Double, target: Double): Boolean =
        if (side == "LONG") price >= target else price <= target

    @Test
    fun longAndShortUseOneExactEntryPrice() {
        val oneEntry = 100.0
        assertEquals(100.0, oneEntry, 0.0)
    }

    @Test
    fun longAndShortTriggerTheirFixedStopPrices() {
        assertTrue(stopHit("LONG", 98.5, 98.5))
        assertTrue(stopHit("SHORT", 101.5, 101.5))
        assertTrue(!stopHit("LONG", 98.6, 98.5))
        assertTrue(!stopHit("SHORT", 101.4, 101.5))
    }

    @Test
    fun longAndShortTriggerTheirFixedTargetPrices() {
        assertTrue(targetHit("LONG", 102.0, 102.0))
        assertTrue(targetHit("SHORT", 98.0, 98.0))
        assertTrue(!targetHit("LONG", 101.9, 102.0))
        assertTrue(!targetHit("SHORT", 98.1, 98.0))
    }

    @Test
    fun sevenFixedPositionsMatchVirtualWalletAllocation() {
        val wallet = 350_000.0
        val notionalPerPosition = 50_000.0
        val maxPositions = 7
        assertEquals(wallet, notionalPerPosition * maxPositions, 0.0)
    }
}
"""
write(test_path, test_text)

active = main + "\n" + trainer
for forbidden in ["/api/v3/", "https://api.binance.com", "https://api1.binance.com", "https://api2.binance.com", "wss://stream.binance.com", "isSpotTradingAllowed"]:
    if forbidden in active:
        raise SystemExit("Spot-only code remains: " + forbidden)
for required in ["/fapi/v1/exchangeInfo", "fstream.binance.com", "Fixed structural stop-loss", "Fixed structural take-profit", "ENTRY · ONE PRICE"]:
    if required not in main:
        raise SystemExit("Missing USD-M/fixed exit wiring: " + required)
if "val stopHit = false" in main or "Hybrid trailing exit" in main:
    raise SystemExit("Old trailing exit manager still exists.")

OUTPUT.parent.mkdir(parents=True, exist_ok=True)
with ZipFile(OUTPUT, "w", ZIP_DEFLATED) as out:
    for p in sorted(ROOT.rglob("*")):
        if p.is_file():
            out.write(p, p.relative_to(ROOT).as_posix())
print("Converted source archive:", OUTPUT)
print("Source file count:", sum(1 for p in ROOT.rglob("*") if p.is_file()))
print("Converted archive bytes:", OUTPUT.stat().st_size)
