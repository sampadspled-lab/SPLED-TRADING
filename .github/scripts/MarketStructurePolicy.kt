package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.max

internal data class IntradayStructureResult(
    val eligible: Boolean,
    val falseBreakConfirmed: Boolean,
    val sweepExtreme: Double?,
    val continuationStrength: Double,
    val state: String
)

/** Deterministic 1m liquidity-sweep and directional-continuation check. */
internal object MarketStructurePolicy {
    const val MIN_CONTINUATION_STRENGTH = 55.0

    fun assess(side: String, bars: List<OhlcCandle>, referenceLevel: Double?): IntradayStructureResult {
        if (side != "LONG" && side != "SHORT") return result(false, "INVALID_SIDE")
        if (bars.size < 20 || bars.any {
                !it.open.isFinite() || !it.high.isFinite() || !it.low.isFinite() ||
                    !it.close.isFinite() || !it.volume.isFinite() || it.low <= 0.0 ||
                    it.high < it.low || it.volume < 0.0
            }) return result(false, "INSUFFICIENT_1M_DATA")

        val recent = bars.takeLast(5)
        val atrBars = bars.takeLast(15)
        var atr = 0.0
        for (i in 1 until atrBars.size) {
            val b = atrBars[i]
            val prev = atrBars[i - 1].close
            atr += max(b.high - b.low, max(abs(b.high - prev), abs(b.low - prev)))
        }
        atr /= (atrBars.size - 1).coerceAtLeast(1)
        if (!atr.isFinite() || atr <= 0.0) return result(false, "INVALID_1M_ATR")

        val long = side == "LONG"
        val signedMoveAtr = (if (long) 1.0 else -1.0) * (recent.last().close - recent.first().open) / atr
        val moveScore = (50.0 + signedMoveAtr * 50.0).coerceIn(0.0, 100.0)
        val aligned = recent.filter { b ->
            val body = if (long) b.close - b.open else b.open - b.close
            body >= (b.high - b.low).coerceAtLeast(1e-12) * 0.15
        }
        val directionScore = aligned.size / recent.size.toDouble() * 100.0
        val closeScore = recent.map { b ->
            val location = (b.close - b.low) / (b.high - b.low).coerceAtLeast(1e-12)
            if (long) location else 1.0 - location
        }.average().coerceIn(0.0, 1.0) * 100.0
        val totalVolume = recent.sumOf { it.volume }.coerceAtLeast(1e-12)
        val alignedVolume = aligned.sumOf { it.volume }
        val volumeScore = (alignedVolume / totalVolume).coerceIn(0.0, 1.0) * 100.0
        val strength = (moveScore * 0.30 + directionScore * 0.25 + closeScore * 0.25 + volumeScore * 0.20)
            .coerceIn(0.0, 100.0)

        val level = referenceLevel?.takeIf { it.isFinite() && it > 0.0 }
        if (level == null) {
            val ok = strength >= MIN_CONTINUATION_STRENGTH
            return IntradayStructureResult(ok, false, null, strength,
                if (ok) "CONTINUATION" else "WEAK_CONTINUATION")
        }
        val sweepBars = bars.takeLast(8).filter { b ->
            if (long) b.low < level && b.close > level else b.high > level && b.close < level
        }
        val lastTwo = bars.takeLast(2)
        val reclaimed = lastTwo.all { if (long) it.close > level else it.close < level }
        val acceptedBeyond = lastTwo.all { if (long) it.close < level else it.close > level }
        val latestBeyond = if (long) bars.last().close < level else bars.last().close > level
        val falseBreak = sweepBars.isNotEmpty() && reclaimed
        val extreme = if (sweepBars.isEmpty()) null
            else if (long) sweepBars.minOf { it.low } else sweepBars.maxOf { it.high }
        val state = when {
            acceptedBeyond -> if (long) "BREAKDOWN_ACCEPTED" else "BREAKOUT_ACCEPTED"
            sweepBars.isNotEmpty() && !falseBreak -> "SWEEP_RECLAIM_PENDING"
            latestBeyond -> "LEVEL_BREAK_PENDING"
            falseBreak -> "FALSE_BREAK_RECLAIM"
            strength < MIN_CONTINUATION_STRENGTH -> "WEAK_CONTINUATION"
            else -> "CONTINUATION"
        }
        val ok = state !in setOf("BREAKDOWN_ACCEPTED", "BREAKOUT_ACCEPTED", "SWEEP_RECLAIM_PENDING", "LEVEL_BREAK_PENDING") &&
            strength >= MIN_CONTINUATION_STRENGTH
        return IntradayStructureResult(ok, falseBreak, extreme, strength, state)
    }

    private fun result(eligible: Boolean, state: String) =
        IntradayStructureResult(eligible, false, null, 0.0, state)
}
