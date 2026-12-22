package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt
import java.util.concurrent.ConcurrentHashMap

internal data class MinuteBar(
    val openTime: Long,
    val closeTime: Long,
    val open: Double,
    val high: Double,
    val low: Double,
    val close: Double,
    val volume: Double
)

internal data class FreshTradePlan(
    val target: Double,
    val stop: Double,
    val targetPct: Double,
    val stopPct: Double,
    val rangeLow: Double,
    val rangeHigh: Double
)

internal data class FreshLiveQuote(val price: Double, val eventTimeMs: Long, val receivedAtMs: Long)

/** In-memory cache populated only by exchange-timestamped USD-M WebSocket ticks. */
internal object LiveQuoteCache {
    private val quotes = ConcurrentHashMap<String, FreshLiveQuote>()

    fun update(symbol: String, price: Double, eventTimeMs: Long, receivedAtMs: Long) {
        if (symbol.endsWith("USDT") && price.isFinite() && price > 0.0 && eventTimeMs > 0L) {
            quotes[symbol] = FreshLiveQuote(price, eventTimeMs, receivedAtMs)
        }
    }

    fun getFresh(symbol: String, exchangeNowMs: Long): FreshLiveQuote? {
        val quote = quotes[symbol] ?: return null
        return quote.takeIf {
            exchangeNowMs - it.eventTimeMs in 0L..FreshSignalEngine.MAX_QUOTE_AGE_MS &&
                System.currentTimeMillis() - it.receivedAtMs <= FreshSignalEngine.MAX_QUOTE_AGE_MS
        }
    }

    fun clear() = quotes.clear()
}

/** Deterministic 1m trigger + 45m level planner. Scores are not probabilities. */
internal object FreshSignalEngine {
    const val MIN_TARGET_PCT = 0.55
    const val MAX_TARGET_PCT = 2.50
    const val MAX_STOP_PCT = 1.50
    const val MAX_QUOTE_AGE_MS = 5_000L
    const val MAX_CLOSED_1M_AGE_MS = 65_000L

    fun parseClosedBars(raw: org.json.JSONArray, serverTimeMs: Long): List<MinuteBar> {
        val out = ArrayList<MinuteBar>(raw.length())
        for (i in 0 until raw.length()) {
            val k = raw.optJSONArray(i) ?: continue
            if (k.length() < 7) continue
            val closeTime = k.optLong(6, 0L)
            if (closeTime <= 0L || closeTime >= serverTimeMs) continue
            val bar = MinuteBar(
                k.optLong(0), closeTime,
                k.optString(1).toDoubleOrNull() ?: continue,
                k.optString(2).toDoubleOrNull() ?: continue,
                k.optString(3).toDoubleOrNull() ?: continue,
                k.optString(4).toDoubleOrNull() ?: continue,
                k.optString(5).toDoubleOrNull() ?: continue
            )
            if (bar.open > 0.0 && bar.low > 0.0 && bar.high >= bar.low && bar.close > 0.0 && bar.volume >= 0.0) out.add(bar)
        }
        return out.sortedBy { it.openTime }
    }

    fun isFreshQuote(serverTimeMs: Long, quoteTimeMs: Long): Boolean =
        quoteTimeMs > 0L && quoteTimeMs <= serverTimeMs + 1_000L && serverTimeMs - quoteTimeMs <= MAX_QUOTE_AGE_MS

    fun isFreshBars(serverTimeMs: Long, bars: List<MinuteBar>): Boolean {
        val last = bars.lastOrNull() ?: return false
        return bars.size >= 40 && last.closeTime < serverTimeMs &&
            serverTimeMs - last.closeTime <= MAX_CLOSED_1M_AGE_MS
    }

    fun plan(side: String, entry: Double, bars: List<MinuteBar>): FreshTradePlan? {
        if (side != "LONG" && side != "SHORT") return null
        if (!entry.isFinite() || entry <= 0.0 || bars.size < 40) return null
        val last = bars.last()
        // Never chase a breakout after the live tick has drifted materially from the closed 1m trigger.
        val triggerDriftPct = abs((entry / last.close - 1.0) * 100.0)
        if (!triggerDriftPct.isFinite() || triggerDriftPct > 0.20) return null
        val prior = bars.dropLast(1).takeLast(15)
        if (prior.size < 12) return null
        val range = (last.high - last.low).coerceAtLeast(entry * 1e-8)
        val body = abs(last.close - last.open)
        val bodyRatio = body / range
        val closeLocation = (last.close - last.low) / range
        val avgVolume = bars.dropLast(1).takeLast(20).map { it.volume }.average().coerceAtLeast(1e-12)
        val volumeRatio = last.volume / avgVolume
        val closes = bars.takeLast(22).map { it.close }
        val ema9 = ema(closes.takeLast(18), 9)
        val ema21 = ema(closes, 21)
        val momentum3 = (last.close / bars[bars.lastIndex - 3].close - 1.0) * 100.0
        val swingHigh = prior.maxOf { it.high }
        val swingLow = prior.minOf { it.low }

        val bullish = side == "LONG"
        val directionalCandle = if (bullish) last.close > last.open && closeLocation >= 0.68
            else last.close < last.open && closeLocation <= 0.32
        val directionalMomentum = if (bullish) momentum3 >= 0.10 else momentum3 <= -0.10
        val trendAligned = if (bullish) last.close > ema9 && ema9 > ema21
            else last.close < ema9 && ema9 < ema21
        val brokeAndHeld = if (bullish) last.close > swingHigh * 1.00025 && last.low <= swingHigh * 1.0015
            else last.close < swingLow * 0.99975 && last.high >= swingLow * 0.9985
        val wickRatio = if (bullish) (last.high - max(last.open, last.close)) / range
            else (min(last.open, last.close) - last.low) / range
        val noExhaustion = if (bullish) (last.close / ema9 - 1.0) * 100.0 <= 0.45
            else (ema9 / last.close - 1.0) * 100.0 <= 0.45
        if (!directionalCandle || bodyRatio < 0.42 || !directionalMomentum || !trendAligned ||
            !brokeAndHeld || volumeRatio < 1.15 || wickRatio > 0.30 || !noExhaustion) return null

        var atr = 0.0
        val atrBars = bars.takeLast(15)
        for (i in 1 until atrBars.size) {
            val b = atrBars[i]
            val previousClose = atrBars[i - 1].close
            atr += max(b.high - b.low, max(abs(b.high - previousClose), abs(b.low - previousClose)))
        }
        atr /= (atrBars.size - 1).coerceAtLeast(1)
        val atrPct = atr / entry * 100.0
        if (!atrPcct.isFinite() || atrPct <= 0.0) return null

        val structure = bars.dropLast(1).takeLast(8)
        val stop = if (bullish) structure.minOf { it.low } - atr * 0.25
            else structure.maxOf { it.high } + atr * 0.25
        val stopPct = if (bullish) (entry - stop) / entry * 100.0 else (stop - entry) / entry * 100.0
        if (!stopPct.isFinite() || stopPct <= 0.05 || stopPct > MAX_STOP_PCT) return null

        val fiveBarMomentum = abs((last.close / bars[bars.lastIndex - 5].close - 1.0) * 100.0)
        val projected45m = max(atrPcct * sqrt(45.0) * 1.20, fiveBarMomentum * 1.50)
        var targetPct = (projected45m * 0.78).coerceAtMost(MAX_TARGET_PCT)
        if (targetPct < MIN_TARGET_PCT) return null

        val previous30 = bars.dropLast(1).takeLast(30)
        val overheadRoom = if (bullish) previous30.map { it.high }.filter { it > entry }
            .minOrNull()?.let { (it / entry - 1.0) * 100.0 }
            else previous30.map { it.low }.filter { it < entry }
                .maxOrNull()?.let { (entry / it - 1.0) * 100.0 }
        if (overheadRoom != null) {
            targetPct = min(targetPct, overheadRoom - 0.05)
            if (targetPct < MIN_TARGET_PCT) return null
        }
        if (targetPct <= 0.50 || targetPct > MAX_TARGET_PCT || targetPct < stopPct) return null

        val target = if (bullish) entry * (1.0 + targetPct / 100.0)
            else entry * (1.0 - targetPct / 100.0)
        val rangeLow = if (bullish) entry else entry * (1.0 - projected45m.coerceAtMost(MAX_TARGET_PCT) / 100.0)
        val rangeHigh = if (bullish) entry * (1.0 + projected45m.coerceAtMost(MAX_TARGET_PCT) / 100.0) else entry
        return FreshTradePlan(target, stop, targetPct, stopPct, rangeLow, rangeHigh)
    }

    private fun ema(values: List<Double>, period: Int): Double {
        if (values.size < period) return Double.NaN
        val k = 2.0 / (period + 1.0)
        var value = values.take(period).average()
        for (i in period until values.size) value = values[i] * k + value * (1.0 - k)
        return value
    }
}
