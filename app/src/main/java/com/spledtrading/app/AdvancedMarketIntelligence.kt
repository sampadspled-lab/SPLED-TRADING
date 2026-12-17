package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.max

/** Aggregate notional in the first visible order-book levels. */
internal data class OrderBookNotional(
    val bidNotional: Double,
    val askNotional: Double
) {
    fun imbalance(): Double? {
        if (!bidNotional.isFinite() || !askNotional.isFinite() ||
            bidNotional < 0.0 || askNotional < 0.0
        ) return null
        val total = bidNotional + askNotional
        if (total <= 0.0) return null
        return ((bidNotional - askNotional) / total).takeIf { it.isFinite() }
    }
}

internal data class AdvancedContextAdjustment(
    /** Ranking-only adjustment; this object never accepts or rejects a trade. */
    val scoreAdjustment: Double,
    val summary: String,
    /** Entry-time context values for outcome attribution; these never alter execution. */
    val featureValues: Map<String, Double> = emptyMap()
)

/**
 * Adds independent technical context to an already valid 3m setup.
 *
 * Higher timeframes, structure, taker-flow delta, OI and depth are deliberately
 * soft inputs. Missing or conflicting context changes ranking only; it does not
 * suppress a candidate or relax the base execution/risk checks.
 */
internal object AdvancedMarketIntelligence {
    fun evaluate(
        side: String,
        threeMinuteBars: List<OhlcCandle>,
        fifteenMinuteBars: List<OhlcCandle>,
        oneHourBars: List<OhlcCandle>,
        btcThreeMinuteBars: List<OhlcCandle>,
        openInterestChangePct: Double? = null,
        orderBook: OrderBookNotional? = null
    ): AdvancedContextAdjustment {
        if (side != "LONG" && side != "SHORT") {
            return AdvancedContextAdjustment(0.0, "advanced context unavailable")
        }

        val direction = if (side == "LONG") 1.0 else -1.0
        var adjustment = 0.0
        val notes = mutableListOf<String>()
        val features = linkedMapOf<String, Double>()

        fun applyFrame(name: String, bars: List<OhlcCandle>, weight: Double, key: String) {
            val trend = trendDirection(bars)
            features[key] = (trend * direction).toDouble()
            if (trend == 0) return
            val aligned = trend * direction > 0.0
            adjustment += if (aligned) weight else -weight
            notes += "$name ${if (aligned) "aligned" else "opposed"}"
        }
        applyFrame("15m", fifteenMinuteBars, 2.0, "htf_15m_alignment")
        applyFrame("1h", oneHourBars, 1.0, "htf_1h_alignment")

        val structure = structureEvent(threeMinuteBars)
        features["structure_event_alignment"] = (structure.direction * direction).toDouble()
        if (structure.direction != 0) {
            val aligned = structure.direction * direction > 0.0
            adjustment += if (aligned) 2.0 else -2.0
            notes += "${if (aligned) "supportive" else "opposing"} ${structure.label}"
        }

        val cvdWindows = listOf(5, 10, 20)
        val cvd = cvdWindows.map { window -> cvdDeltaRatio(threeMinuteBars, window) }
        cvdWindows.zip(cvd).forEach { (window, value) ->
            if (value != null) features["cvd_${window}_directional"] = value * direction
        }
        val availableCvd = cvd.filterNotNull()
        if (availableCvd.isNotEmpty()) {
            val alignedCount = availableCvd.count { it * direction >= 0.06 }
            val opposingCount = availableCvd.count { it * direction <= -0.06 }
            adjustment += when {
                alignedCount >= 2 -> 2.0
                alignedCount == 1 && opposingCount == 0 -> 1.0
                opposingCount >= 2 -> -2.0
                opposingCount == 1 && alignedCount == 0 -> -1.0
                else -> 0.0
            }
            notes += "taker delta " + availableCvd.joinToString("/") { "%+.2f".format(it) }
        }

        val relativeStrength = relativeStrengthPct(threeMinuteBars, btcThreeMinuteBars)
        if (relativeStrength != null) {
            val signedStrength = relativeStrength * direction
            features["btc_relative_strength_directional_pct"] = signedStrength
            if (signedStrength >= 0.03) {
                adjustment += 1.0
                notes += "relative strength supportive"
            } else if (signedStrength <= -0.03) {
                adjustment -= 1.0
                notes += "relative strength weak"
            }
        }

        if (openInterestChangePct != null && openInterestChangePct.isFinite()) {
            features["open_interest_change_pct"] = openInterestChangePct
            val signedMomentum = recentReturnPct(threeMinuteBars, 6)?.times(direction)
            if (signedMomentum != null && abs(openInterestChangePct) >= 0.10) {
                val points = when {
                    openInterestChangePct >= 0.10 && signedMomentum >= 0.03 -> 2.0
                    openInterestChangePct >= 0.10 && signedMomentum <= -0.03 -> -2.0
                    openInterestChangePct <= -0.10 && signedMomentum >= 0.03 -> 1.0
                    openInterestChangePct <= -0.10 && signedMomentum <= -0.03 -> -1.0
                    else -> 0.0
                }
                adjustment += points
                notes += "OI ${if (openInterestChangePct >= 0.0) "+" else ""}${"%.2f".format(openInterestChangePct)}%"
            }
        }

        val bookImbalance = orderBook?.imbalance()
        if (bookImbalance != null) {
            val signedPressure = bookImbalance * direction
            features["order_book_imbalance_directional"] = signedPressure
            when {
                signedPressure >= 0.12 -> {
                    adjustment += 2.0
                    notes += "depth pressure supportive"
                }
                signedPressure <= -0.12 -> {
                    adjustment -= 2.0
                    notes += "depth pressure opposing"
                }
                else -> notes += "depth balanced"
            }
        }

        val summary = if (notes.isEmpty()) {
            "advanced context n/a · base 3m setup retained"
        } else {
            "advanced: " + notes.joinToString(" · ")
        }
        return AdvancedContextAdjustment(
            scoreAdjustment = adjustment.coerceIn(-6.0, 8.0),
            summary = summary,
            featureValues = features
        )
    }

    private data class StructureEvent(val direction: Int, val label: String)

    private fun structureEvent(bars: List<OhlcCandle>): StructureEvent {
        if (bars.size < 15) return StructureEvent(0, "")
        val start = max(2, bars.size - 42)
        val end = bars.lastIndex - 2
        if (end < start) return StructureEvent(0, "")
        var swingHigh: Double? = null
        var swingLow: Double? = null
        for (i in start..end) {
            val current = bars[i]
            val highPivot = current.high >= bars[i - 1].high &&
                current.high > bars[i - 2].high &&
                current.high >= bars[i + 1].high &&
                current.high > bars[i + 2].high
            val lowPivot = current.low <= bars[i - 1].low &&
                current.low < bars[i - 2].low &&
                current.low <= bars[i + 1].low &&
                current.low < bars[i + 2].low
            if (highPivot) swingHigh = current.high
            if (lowPivot) swingLow = current.low
        }

        val last = bars.last()
        val low = swingLow
        val high = swingHigh
        if (low != null && last.low < low && last.close > low) {
            return StructureEvent(1, "bullish liquidity sweep")
        }
        if (high != null && last.high > high && last.close < high) {
            return StructureEvent(-1, "bearish liquidity sweep")
        }
        if (high != null && last.close > high) {
            return StructureEvent(1, "bullish BOS")
        }
        if (low != null && last.close < low) {
            return StructureEvent(-1, "bearish BOS")
        }
        return StructureEvent(0, "")
    }

    private fun trendDirection(bars: List<OhlcCandle>): Int {
        if (bars.size < 25) return 0
        val closes = bars.map { it.close }
        if (closes.any { !it.isFinite() || it <= 0.0 }) return 0
        val fast = ema(closes, 8)
        val slow = ema(closes, 21)
        val priorFast = ema(closes.dropLast(2), 8)
        val last = closes.last()
        return when {
            fast > slow && fast > priorFast && last >= fast -> 1
            fast < slow && fast < priorFast && last <= fast -> -1
            else -> 0
        }
    }

    private fun cvdDeltaRatio(bars: List<OhlcCandle>, window: Int): Double? {
        val complete = bars.takeLast(window).filter {
            it.volume.isFinite() && it.volume > 0.0 &&
                it.takerBuyVolume != null && it.takerBuyVolume.isFinite() &&
                it.takerBuyVolume >= 0.0 && it.takerBuyVolume <= it.volume * 1.001
        }
        if (complete.size < minOf(3, window)) return null
        val total = complete.sumOf { it.volume }
        if (total <= 0.0) return null
        val buy = complete.sumOf { it.takerBuyVolume ?: 0.0 }
        return ((2.0 * buy - total) / total).takeIf { it.isFinite() }
    }

    private fun relativeStrengthPct(
        coinBars: List<OhlcCandle>,
        btcBars: List<OhlcCandle>
    ): Double? {
        val coin = recentReturnPct(coinBars, 6) ?: return null
        val btc = recentReturnPct(btcBars, 6) ?: return null
        return (coin - btc).takeIf { it.isFinite() }
    }

    private fun recentReturnPct(bars: List<OhlcCandle>, periods: Int): Double? {
        if (bars.size <= periods) return null
        val previous = bars[bars.lastIndex - periods].close
        val current = bars.last().close
        if (!previous.isFinite() || !current.isFinite() || previous <= 0.0 || current <= 0.0) return null
        return ((current / previous - 1.0) * 100.0).takeIf { it.isFinite() }
    }

    private fun ema(values: List<Double>, period: Int): Double {
        if (values.size < period) return Double.NaN
        val multiplier = 2.0 / (period + 1.0)
        var result = values.take(period).average()
        for (i in period until values.size) {
            result = values[i] * multiplier + result * (1.0 - multiplier)
        }
        return result
    }
}
