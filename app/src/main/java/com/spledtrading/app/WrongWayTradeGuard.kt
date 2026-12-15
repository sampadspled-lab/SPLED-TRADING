package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

internal data class WrongWayAssessment(
    val accepted: Boolean,
    val reason: String,
    val signedMomentumPct: Double = 0.0,
    val signedEmaSlopePct: Double = 0.0
)

/**
 * Entry-side safety gate. It rejects a technically valid-looking setup when the
 * latest completed bars or the live quote have begun moving against its side.
 * This reduces common counter-momentum and exhaustion entries; it is not a loss guarantee.
 */
internal object WrongWayTradeGuard {
    private const val MIN_THREE_BAR_MOMENTUM_PCT = 0.010
    private const val MIN_EMA_SLOPE_PCT = 0.0005
    const val MAX_ADVERSE_LIVE_MOVE_PCT = 0.12

    fun assess(candles: List<OhlcCandle>, side: String): WrongWayAssessment {
        if (side != "LONG" && side != "SHORT") {
            return WrongWayAssessment(false, "invalid trade side")
        }
        if (candles.size < 12) return WrongWayAssessment(false, "not enough bars for direction guard")
        val closes = candles.map { it.close }
        if (closes.any { !it.isFinite() || it <= 0.0 }) {
            return WrongWayAssessment(false, "invalid closes")
        }

        val last = candles.last()
        val previous = candles[candles.lastIndex - 1]
        val direction = if (side == "LONG") 1.0 else -1.0
        val momentumPct = direction * (last.close / candles[candles.lastIndex - 3].close - 1.0) * 100.0
        val lastThreeChanges = (candles.lastIndex - 2..candles.lastIndex).map { i ->
            direction * (candles[i].close / candles[i - 1].close - 1.0) * 100.0
        }
        val alignedCloses = lastThreeChanges.count { it > 0.0 }

        val emaNow = ema(closes, 8)
        val emaThen = ema(closes.dropLast(2), 8)
        val emaSlopePct = direction * (emaNow / emaThen - 1.0) * 100.0
        val closeOnCorrectSide = direction * (last.close - emaNow) >= 0.0

        val barRange = (last.high - last.low).coerceAtLeast(1e-12)
        val upperWickPct = (last.high - max(last.open, last.close)) / barRange
        val lowerWickPct = (min(last.open, last.close) - last.low) / barRange
        val closeLocation = (last.close - last.low) / barRange
        val exhaustionAgainstLong = side == "LONG" &&
            upperWickPct >= 0.55 && closeLocation <= 0.65
        val exhaustionAgainstShort = side == "SHORT" &&
            lowerWickPct >= 0.55 && closeLocation >= 0.35

        val lowerHighAndLow = last.high < previous.high && last.low < previous.low
        val higherHighAndLow = last.high > previous.high && last.low > previous.low
        val brokenStructure = (side == "LONG" && lowerHighAndLow) ||
            (side == "SHORT" && higherHighAndLow)

        val failures = mutableListOf<String>()
        if (momentumPct < MIN_THREE_BAR_MOMENTUM_PCT) failures += "3-bar momentum against $side"
        if (alignedCloses < 2) failures += "recent closes not aligned"
        if (emaSlopePct < MIN_EMA_SLOPE_PCT || !closeOnCorrectSide) failures += "EMA8 slope/price alignment failed"
        if (exhaustionAgainstLong || exhaustionAgainstShort) failures += "opposite-wick exhaustion"
        if (brokenStructure) failures += "micro-structure reversal"
        return WrongWayAssessment(
            accepted = failures.isEmpty(),
            reason = if (failures.isEmpty()) "wrong-way guard passed" else failures.joinToString(", "),
            signedMomentumPct = momentumPct,
            signedEmaSlopePct = emaSlopePct
        )
    }

    /** Recheck live last/mark/entry quote direction before a candidate can become a signal. */
    fun liveDirectionIntact(
        side: String,
        referencePrice: Double,
        livePrice: Double,
        markPrice: Double,
        entryQuotePrice: Double
    ): Boolean {
        if (side != "LONG" && side != "SHORT") return false
        if (listOf(referencePrice, livePrice, markPrice, entryQuotePrice).any {
                !it.isFinite() || it <= 0.0
            }) return false
        val adversePct = when (side) {
            "LONG" -> max(
                (referencePrice - livePrice) / referencePrice * 100.0,
                max(
                    (referencePrice - markPrice) / referencePrice * 100.0,
                    (referencePrice - entryQuotePrice) / referencePrice * 100.0
                )
            )
            else -> max(
                (livePrice - referencePrice) / referencePrice * 100.0,
                max(
                    (markPrice - referencePrice) / referencePrice * 100.0,
                    (entryQuotePrice - referencePrice) / referencePrice * 100.0
                )
            )
        }
        return adversePct <= MAX_ADVERSE_LIVE_MOVE_PCT
    }

    private fun ema(values: List<Double>, period: Int): Double {
        if (values.size < period) return Double.NaN
        val multiplier = 2.0 / (period + 1.0)
        var value = values.take(period).average()
        for (i in period until values.size) {
            value = values[i] * multiplier + value * (1.0 - multiplier)
        }
        return value
    }
}
