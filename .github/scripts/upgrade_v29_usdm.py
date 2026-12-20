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
        // Adaptive one-sided wick-noise buffer from the last 20 closed 15m candles.
        val wickStart = max(0, k15.length() - 20)
        val directionalWicks = (wickStart until k15.length()).map { idx ->
            val bar = k15.getJSONArray(idx)
            val open = bar.getDouble(1)
            val high = bar.getDouble(2)
            val low = bar.getDouble(3)
            val close = bar.getDouble(4)
            if (side == "LONG") (min(open, close) - low).coerceAtLeast(0.0)
            else (high - max(open, close)).coerceAtLeast(0.0)
        }.sorted()
        val wickBuffer = if (directionalWicks.size >= 8)
            directionalWicks[((directionalWicks.size - 1) * 0.75).toInt()] else 0.0
        val buffer = max(atr * 0.12, wickBuffer)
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

# V2.9 market-data, entry-validation and risk-accounting hardening.
if "import kotlinx.coroutines.async" not in main:
    main = main.replace(
        "import kotlinx.coroutines.delay\n",
        "import kotlinx.coroutines.delay\n"
        "import kotlinx.coroutines.async\n"
        "import kotlinx.coroutines.awaitAll\n"
        "import kotlinx.coroutines.coroutineScope\n"
        "import kotlinx.coroutines.sync.Semaphore\n"
        "import kotlinx.coroutines.sync.withPermit\n",
        1
    )

risk_objects = """
internal object MarketBarPolicy {
    fun isClosed(closeTimeMs: Long, serverTimeMs: Long): Boolean =
        closeTimeMs < serverTimeMs
}

internal object ExitRiskPolicy {
    fun isValid(side: String, entry: Double, stop: Double, target: Double): Boolean {
        if (!entry.isFinite() || !stop.isFinite() || !target.isFinite()) return false
        if (entry <= 0.0 || stop <= 0.0 || target <= 0.0) return false
        return when (side) {
            "LONG" -> stop < entry && target > entry
            "SHORT" -> target < entry && stop > entry
            else -> false
        }
    }

    fun estimatedStopRisk(
        side: String, entry: Double, stop: Double, qty: Double,
        feeRate: Double, slipRate: Double, fx: Double
    ): Double {
        if (!entry.isFinite() || !stop.isFinite() || !qty.isFinite() ||
            !feeRate.isFinite() || !slipRate.isFinite() || !fx.isFinite()) return 0.0
        if (entry <= 0.0 || stop <= 0.0 || qty <= 0.0 || feeRate < 0.0 ||
            slipRate < 0.0 || slipRate >= 1.0 || fx <= 0.0) return 0.0
        val stopExit = when (side) {
            "LONG" -> {
                if (stop >= entry) return 0.0
                stop * (1.0 - slipRate)
            }
            "SHORT" -> {
                if (stop <= entry) return 0.0
                stop * (1.0 + slipRate)
            }
            else -> return 0.0
        }
        val grossLoss = if (side == "LONG")
            (entry - stopExit) * qty * fx
        else
            (stopExit - entry) * qty * fx
        val entryFee = entry * qty * fx * feeRate
        val stopExitFee = stopExit * qty * fx * feeRate
        return (grossLoss + entryFee + stopExitFee).coerceAtLeast(0.0)
    }
}

internal object TradeEligibilityPolicy {
    const val MAX_STOP_PCT = 1.20
    const val MIN_TARGET_PCT = 0.50
    const val MIN_ATR_PCT = 0.80
    const val MIN_VOLUME_RATIO = 1.50

    fun isEligible(side: String, entry: Double, stop: Double, target: Double,
                   atrPct: Double, volumeRatio: Double): Boolean {
        if (!ExitRiskPolicy.isValid(side, entry, stop, target)) return false
        if (!atrPct.isFinite() || !volumeRatio.isFinite()) return false
        val stopPct = kotlin.math.abs(entry - stop) / entry * 100.0
        val targetPct = kotlin.math.abs(target - entry) / entry * 100.0
        return stopPct <= MAX_STOP_PCT + 1e-9 &&
            targetPct + 1e-9 >= MIN_TARGET_PCT &&
            atrPct + 1e-9 >= MIN_ATR_PCT &&
            volumeRatio + 1e-9 >= MIN_VOLUME_RATIO
    }
}
"""
marker = ")\ndata class PaperPosition("
if marker not in main:
    raise SystemExit("Could not find Signal/PaperPosition declaration boundary.")
main = main.replace(marker, ")\n\n" + risk_objects + "\ndata class PaperPosition(", 1)

old_signal = """data class Signal(
    val symbol: String, val side: String, val score: Double, val entry: Double,
    val target: Double, val stop: Double, val stopPct: Double, val reason: String,
    val mlSide: String, val mlConfidence: Double
)"""
new_signal = """data class Signal(
    val symbol: String, val side: String, val score: Double, val entry: Double,
    val target: Double, val stop: Double, val stopPct: Double,
    val atrPct: Double, val volumeRatio: Double, val reason: String,
    val mlSide: String, val mlConfidence: Double
)"""
if old_signal not in main:
    raise SystemExit("Could not locate Signal data class.")
main = main.replace(old_signal, new_signal, 1)

scan_start = main.find("    suspend fun scan(")
scan_end = main.find("    private fun buildSignal(", scan_start)
if scan_start < 0 or scan_end < 0:
    raise SystemExit("Could not locate V2.9 scan/buildSignal boundaries.")
new_scan = """    private fun keepClosedKlines(raw: JSONArray, serverTimeMs: Long): JSONArray {
        val closed = JSONArray()
        for (i in 0 until raw.length()) {
            val row = raw.getJSONArray(i)
            if (row.length() > 6 && MarketBarPolicy.isClosed(row.optLong(6, Long.MAX_VALUE), serverTimeMs)) {
                closed.put(row)
            }
        }
        return closed
    }

    suspend fun scan(onUniverseReady: (Map<String, Double>) -> Unit = {}): ScanResult = withContext(Dispatchers.IO) {
        // Freeze the scan's time reference once; unfinished exchange candles are never indicators.
        val serverTime = JSONObject(get("/fapi/v1/time")).getLong("serverTime")
        val info = JSONObject(get("/fapi/v1/exchangeInfo")).getJSONArray("symbols")
        val tickers = JSONArray(get("/fapi/v1/ticker/24hr"))
        val allowed = HashSet<String>()
        val excludedAssets = setOf("USDC","FDUSD","TUSD","USDP","DAI","BUSD","USDE","USDS","USTC")
        val leveragedSuffix = Regex("(UP|DOWN|BULL|BEAR|[235]L|[235]S)USDT$")
        for (i in 0 until info.length()) {
            val s = info.getJSONObject(i)
            val symbol = s.optString("symbol")
            if (s.optString("status") == "TRADING" &&
                s.optString("quoteAsset") == "USDT" &&
                s.optString("contractType") == "PERPETUAL" &&
                s.optString("marginAsset") == "USDT" &&
                s.optString("baseAsset") !in excludedAssets &&
                !leveragedSuffix.containsMatchIn(symbol)) allowed.add(symbol)
        }
        val ranked = (0 until tickers.length()).map { tickers.getJSONObject(it) }
            .filter { it.optString("symbol") in allowed && it.optDouble("quoteVolume") >= 1_000_000.0 }
            .sortedByDescending {
                val move = kotlin.math.abs(it.optDouble("priceChangePercent"))
                val liquidity = kotlin.math.ln1p(it.optDouble("quoteVolume").coerceAtLeast(0.0))
                move * 0.70 + liquidity * 0.30
            }
            .take(500)

        val prices = mutableMapOf<String, Double>()
        ranked.forEach { row ->
            val px = row.optDouble("lastPrice", Double.NaN)
            if (px.isFinite() && px > 0.0) prices[row.optString("symbol")] = px
        }
        onUniverseReady(prices.toMap())

        val btcTrend = try {
            val btc1h = keepClosedKlines(
                JSONArray(get("/fapi/v1/klines?symbol=BTCUSDT&interval=1h&limit=80")),
                serverTime
            )
            val closes = (0 until btc1h.length()).map { btc1h.getJSONArray(it).getDouble(4) }
            when {
                closes.size < 30 -> "UNKNOWN"
                ema(closes, 9) > ema(closes, 21) * 1.001 -> "BULL"
                ema(closes, 9) < ema(closes, 21) * .999 -> "BEAR"
                else -> "SIDEWAYS"
            }
        } catch (_: Exception) { "UNKNOWN" }

        // Bounded concurrency keeps the 250-pair deep scan timely without launching
        // hundreds of simultaneous Binance requests. Each setup gets a fresh entry quote.
        val permits = Semaphore(8)
        val outcomes: List<Pair<Signal?, String?>> = coroutineScope {
            ranked.take(250).map { row ->
                async {
                    permits.withPermit {
                        val symbol = row.optString("symbol")
                        try {
                            val k15 = keepClosedKlines(
                                JSONArray(get("/fapi/v1/klines?symbol=$symbol&interval=15m&limit=120")),
                                serverTime
                            )
                            val k1h = keepClosedKlines(
                                JSONArray(get("/fapi/v1/klines?symbol=$symbol&interval=1h&limit=70")),
                                serverTime
                            )
                            val k4h = keepClosedKlines(
                                JSONArray(get("/fapi/v1/klines?symbol=$symbol&interval=4h&limit=70")),
                                serverTime
                            )
                            val liveEntry = JSONObject(get("/fapi/v1/ticker/price?symbol=$symbol"))
                                .optDouble("price", Double.NaN)
                            val signal = buildSignal(
                                symbol, k15, k1h, k4h, liveEntry,
                                row.optDouble("priceChangePercent")
                            )
                            Pair(signal, if (signal == null)
                                "Insufficient directional evidence / invalid structural levels" else null)
                        } catch (_: Exception) {
                            Pair<Signal?, String?>(null, "Market data unavailable")
                        }
                    }
                }
            }.awaitAll()
        }

        val signals = mutableListOf<Signal>()
        val rejectionReasons = mutableMapOf<String, Int>()
        outcomes.forEach { outcome ->
            val sig = outcome.first
            if (sig == null) {
                val reason = outcome.second ?: "Market data unavailable"
                rejectionReasons[reason] = (rejectionReasons[reason] ?: 0) + 1
            } else {
                val regimePenalty = if ((btcTrend == "BULL" && sig.side == "SHORT") ||
                    (btcTrend == "BEAR" && sig.side == "LONG")) 7.0 else 0.0
                signals.add(sig.copy(
                    score = (sig.score - regimePenalty).coerceIn(0.0, 99.0),
                    reason = sig.reason + if (regimePenalty > 0) " · BTC counter-trend (-7)" else " · BTC $btcTrend"
                ))
            }
        }
        ScanResult(signals.sortedByDescending { it.score }.take(7), prices, allowed.size,
            ranked.take(250).size, rejectionReasons)
    }

"""
main = main[:scan_start] + new_scan + main[scan_end:]

main = main.replace(
    "private fun buildSignal(symbol: String, k15: JSONArray, k1h: JSONArray, k4h: JSONArray, change: Double): Signal?",
    "private fun buildSignal(symbol: String, k15: JSONArray, k1h: JSONArray, k4h: JSONArray, entryPrice: Double, change: Double): Signal?",
    1
)
old_last = "        val atr = atr(k15)\n        val last = c15.last()\n        if (last <= 0.0 || fast <= 0.0 || slow <= 0.0) return null"
new_last = "        val atr = atr(k15)\n        val last = c15.last()\n        val entry = entryPrice\n        if (last <= 0.0 || entry <= 0.0 || !entry.isFinite() || fast <= 0.0 || slow <= 0.0) return null"
if old_last not in main:
    raise SystemExit("Could not find buildSignal price anchor.")
main = main.replace(old_last, new_last, 1)
atr_entry_anchor = "        val atrPct = atr / last * 100.0"
if atr_entry_anchor not in main:
    raise SystemExit("Could not locate ATR percent calculation.")
main = main.replace(atr_entry_anchor,
    atr_entry_anchor + "\\n        val atrPctAtEntry = atr / entry * 100.0", 1)
old_gate = """        // Keep liquid, tradable volatility; avoid requiring a volume spike on every setup.
        if (volumeRatio < 0.65 || atrPct !in 0.10..4.5) return null"""
new_gate = """        // Hard short-term gates: ATR >=0.8% at the live entry quote and relative volume >=1.5x.
        if (volumeRatio + 1e-9 < 1.50 || atrPctAtEntry + 1e-9 < 0.80 || atrPct > 4.5) return null"""
if old_gate not in main:
    raise SystemExit("Could not locate old ATR/volume gate.")
main = main.replace(old_gate, new_gate, 1)
for old, new in [
    ("val protectedSwing = pivotLows.filter { it < last }.lastOrNull()", "val protectedSwing = pivotLows.filter { it < entry }.lastOrNull()"),
    ("val opposingSwing = pivotHighs.filter { it > last }.minOrNull()", "val opposingSwing = pivotHighs.filter { it > entry }.minOrNull()"),
    ("target = opposingSwing ?: (last + max(atr, abs(last - review) * 1.30))", "target = opposingSwing ?: (entry + max(atr, abs(entry - review) * 1.30))"),
    ("val protectedSwing = pivotHighs.filter { it > last }.lastOrNull()", "val protectedSwing = pivotHighs.filter { it > entry }.lastOrNull()"),
    ("val opposingSwing = pivotLows.filter { it < last }.maxOrNull()", "val opposingSwing = pivotLows.filter { it < entry }.maxOrNull()"),
    ("target = opposingSwing ?: (last - max(atr, abs(review - last) * 1.30))", "target = opposingSwing ?: (entry - max(atr, abs(review - entry) * 1.30))"),
]:
    if old not in main:
        raise SystemExit("Missing structural signal anchor: " + old)
    main = main.replace(old, new, 1)
main = main.replace(
    "        val stopPct = abs(last - review) / last * 100.0",
    "        if (!ExitRiskPolicy.isValid(side, entry, review, target)) return null\n        val stopPct = abs(entry - review) / entry * 100.0\n        if (!TradeEligibilityPolicy.isEligible(side, entry, review, target, atrPctAtEntry, volumeRatio)) return null",
    1
)
main = main.replace(
    "return Signal(symbol, side, combinedScore, last, target, review, stopPct,",
    "return Signal(symbol, side, combinedScore, entry, target, review, stopPct, atrPctAtEntry, volumeRatio,",
    1
)

load_start = main.find("    private fun loadPositions(): List<PaperPosition>")
load_end = main.find("\n\n    private fun loadHistory()", load_start)
if load_start < 0 or load_end < 0:
    raise SystemExit("Could not locate loadPositions.")
new_load = """    private fun loadPositions(): List<PaperPosition> = runCatching {
        val a = JSONArray(prefs.getString("positions", "[]"))
        (0 until a.length()).map {
            val o = a.getJSONObject(it)
            val side = o.getString("side")
            val entry = o.getDouble("entry")
            val qty = o.getDouble("qty")
            val exposure = o.getDouble("exposure")
            val fee = o.getDouble("fee")
            val slip = o.getDouble("slip")
            val stop = o.getDouble("stop")
            val savedRisk = o.optDouble("risk", 0.0)
            val restoredRisk = if (savedRisk > 0.0) savedRisk else
                ExitRiskPolicy.estimatedStopRisk(side, entry, stop, qty, fee, slip, FX_USDT_INR_ESTIMATE)
            PaperPosition(
                o.getString("id"), o.getInt("slot"), o.getString("symbol"), side,
                entry, qty, exposure, o.getDouble("collateral"), restoredRisk,
                stop, o.getDouble("target"), o.getLong("opened"),
                o.getDouble("entryCost"), fee, slip, o.getDouble("last"),
                o.getDouble("peak"), o.optBoolean("targetReached")
            )
        }
    }.getOrDefault(emptyList())"""
main = main[:load_start] + new_load + main[load_end:]

enter_start = main.find("    fun enter(signals: List<Signal>, leverage: Int) {")
enter_end = main.find("    private fun mark(", enter_start)
if enter_start < 0 or enter_end < 0:
    raise SystemExit("Could not locate PaperEngine.enter.")
new_enter = """    fun enter(signals: List<Signal>, leverage: Int) {
        val used = positions.map { it.symbol }.toMutableSet()
        var current = positions.toMutableList()
        for (s in signals) {
            if (current.size >= 7) break
            if (s.score < 60.0 || s.symbol in used) continue
            val slot = (1..7).firstOrNull { n -> current.none { it.slot == n } } ?: break
            val fee = .00075
            val slip = .0005
            // One unleveraged paper entry; the planned stop-risk is tracked explicitly.
            val exposure = SLOT_CAP
            val collateral = exposure
            val entry = if (s.side == "LONG") s.entry * (1.0 + slip) else s.entry * (1.0 - slip)
            val atrPctAtFill = s.atrPct * s.entry / entry
            if (!TradeEligibilityPolicy.isEligible(s.side, entry, s.stop, s.target, atrPctAtFill, s.volumeRatio)) continue
            val qty = exposure / (entry * FX_USDT_INR_ESTIMATE)
            val risk = ExitRiskPolicy.estimatedStopRisk(
                s.side, entry, s.stop, qty, fee, slip, FX_USDT_INR_ESTIMATE
            )
            if (risk <= 0.0 || !risk.isFinite()) continue
            current.add(PaperPosition(UUID.randomUUID().toString(),slot,s.symbol,s.side,entry,qty,exposure,
                collateral,risk,s.stop,s.target,System.currentTimeMillis(),exposure*fee,fee,slip,
                s.entry,s.entry,false))
            used.add(s.symbol)
            tradesToday++
        }
        positions = current
        persist()
    }

"""
main = main[:enter_start] + new_enter + main[enter_end:]

# UI: correct the five/seven mismatch and expose the modeled stop-risk.
main = main.replace('MetricCard("Open positions", "' + chr(36) + '{engine.positions.size} / 5"', 'MetricCard("Open positions", "' + chr(36) + '{engine.positions.size} / 7"')
main = main.replace('PremiumCard("FIVE POSITION SLOTS", "Maximum five simultaneous virtual positions")', 'PremiumCard("SEVEN POSITION SLOTS", "Maximum seven simultaneous virtual positions")')
main = main.replace("(1..5).forEach { slot ->", "(1..7).forEach { slot ->")
main = main.replace("if (slot < 5) HorizontalDivider(color = Panel2)", "if (slot < 7) HorizontalDivider(color = Panel2)")
old_display = 'Text("Exposure ' + chr(36) + '{inr(p.exposureInr)} · Review boundary ' + chr(36) + '{price(p.stop)} · Target ' + chr(36) + '{price(p.target)}", color = Muted, fontSize = 9.sp)'
new_display = 'Text("Exposure ' + chr(36) + '{inr(p.exposureInr)} · Planned loss at SL ' + chr(36) + '{inr(p.riskInr)}", color = Muted, fontSize = 9.sp)\n                                        Text("Stop ' + chr(36) + '{price(p.stop)} · Target ' + chr(36) + '{price(p.target)}", color = Muted, fontSize = 9.sp)'
main = main.replace(old_display, new_display)
main = main.replace(
    '$50,000 fixed notional per trade · 7 positions · no stop-loss or daily loss limit · paper trading only.',
    '$50,000 fixed paper notional · 7 positions · structural stop-loss and take-profit · planned stop-risk tracked · no live orders.'
)
main = main.replace("Rank every viable setup and expose only the five strongest candidates.", "Rank every viable setup and expose only the seven strongest candidates.")
if "val risk = 0.0" in main or "Maximum five simultaneous" in main or "no stop-loss or daily loss limit" in main:
    raise SystemExit("A known V2.9 risk/UI defect remains after patching.")
if "keepClosedKlines" not in main or "ExitRiskPolicy.estimatedStopRisk" not in main or "Semaphore(8)" not in main or "ticker/price?symbol=" not in main or "TradeEligibilityPolicy.isEligible" not in main or "MIN_VOLUME_RATIO" not in main:
    raise SystemExit("V2.9 scan/risk/short-term hardening patch is incomplete.")
write(main_path, main)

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
readme += """

## Short-term setup eligibility
- Reject any setup with structural stop distance above 1.20% of entry.
- Reject any setup whose structural target is less than 0.50% from entry.
- Require 15m ATR of at least 0.80% of the last completed close.
- Require latest completed 15m volume to be at least 1.50x the average of the preceding 20 completed 15m bars.
- The pivot stop cushion is adaptive: max(0.12 ATR, 75th-percentile directional wick over the latest 20 completed 15m bars).
- All four hard eligibility rules are checked again after modeled adverse entry slippage.
"""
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

test_text = """package com.spledtrading.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Regression tests for completed bars, structural exits and short-term gates. */
class HybridExitPolicyTest {
    @Test
    fun onlyServerConfirmedKlinesAreUsed() {
        assertTrue(MarketBarPolicy.isClosed(1_000L, 1_001L))
        assertFalse(MarketBarPolicy.isClosed(1_001L, 1_001L))
        assertFalse(MarketBarPolicy.isClosed(1_002L, 1_001L))
    }

    @Test
    fun validLongAndShortExitPlansAreAccepted() {
        assertTrue(ExitRiskPolicy.isValid("LONG", 100.0, 98.5, 102.0))
        assertTrue(ExitRiskPolicy.isValid("SHORT", 100.0, 101.5, 98.0))
    }

    @Test
    fun invalidOrAlreadyCrossedExitPlansAreRejected() {
        assertFalse(ExitRiskPolicy.isValid("LONG", 100.0, 100.0, 102.0))
        assertFalse(ExitRiskPolicy.isValid("LONG", 100.0, 98.5, 99.9))
        assertFalse(ExitRiskPolicy.isValid("SHORT", 100.0, 99.9, 98.0))
        assertFalse(ExitRiskPolicy.isValid("SHORT", 100.0, 101.5, 100.1))
        assertFalse(ExitRiskPolicy.isValid("LONG", Double.NaN, 98.5, 102.0))
    }

    @Test
    fun plannedStopRiskIncludesAdverseExitSlippageAndBothFees() {
        val risk = ExitRiskPolicy.estimatedStopRisk(
            "LONG", 100.0, 98.5, 10.0, 0.00075, 0.0005, 1.0
        )
        val stopExit = 98.5 * (1.0 - 0.0005)
        val expected = (100.0 - stopExit) * 10.0 +
            100.0 * 10.0 * 0.00075 +
            stopExit * 10.0 * 0.00075
        assertEquals(expected, risk, 1e-9)
        assertTrue(risk > 0.0)
    }

    @Test
    fun invalidStopCannotProduceAnEstimatedRisk() {
        assertEquals(0.0, ExitRiskPolicy.estimatedStopRisk(
            "LONG", 100.0, 101.0, 10.0, 0.00075, 0.0005, 1.0
        ), 0.0)
    }

    @Test
    fun sevenFixedPositionsMatchVirtualWalletAllocation() {
        assertEquals(350_000.0, 50_000.0 * 7.0, 0.0)
    }

    @Test
    fun shortTermRulesAcceptExactBoundaries() {
        assertTrue(TradeEligibilityPolicy.isEligible("LONG", 100.0, 98.8, 100.5, 0.8, 1.5))
        assertTrue(TradeEligibilityPolicy.isEligible("SHORT", 100.0, 101.2, 99.5, 0.8, 1.5))
    }

    @Test
    fun shortTermRulesRejectEachFailedThreshold() {
        assertFalse(TradeEligibilityPolicy.isEligible("LONG", 100.0, 98.79, 100.5, 0.8, 1.5))
        assertFalse(TradeEligibilityPolicy.isEligible("LONG", 100.0, 98.8, 100.49, 0.8, 1.5))
        assertFalse(TradeEligibilityPolicy.isEligible("LONG", 100.0, 98.8, 100.5, 0.79, 1.5))
        assertFalse(TradeEligibilityPolicy.isEligible("LONG", 100.0, 98.8, 100.5, 0.8, 1.49))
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
