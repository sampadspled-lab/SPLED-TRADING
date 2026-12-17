package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.sqrt

internal data class OpportunityTimeEstimate(
    val expectedMovePerMinutePct: Double,
    val estimatedMinutesToTarget: Double,
    val speedLabel: String
)

/**
 * Ranks executable futures setups by net quality first, then expected time-to-target.
 * The time estimate is a volatility/momentum heuristic, not a calibrated probability
 * and never a forced holding-time exit.
 */
internal object OpportunityRankingPolicy {
    fun estimateTimeToTarget(
        targetGrossMovePct: Double,
        atrPctPerCandle: Double,
        momentumPctOverThreeCandles: Double,
        timeframeMinutes: Int
    ): OpportunityTimeEstimate? {
        if (!targetGrossMovePct.isFinite() || targetGrossMovePct <= 0.0) return null
        if (!atrPctPerCandle.isFinite() || atrPctPerCandle <= 0.0) return null
        if (!momentumPctOverThreeCandles.isFinite() || timeframeMinutes !in 1..60) return null

        val interval = timeframeMinutes.toDouble()
        val momentumPace = abs(momentumPctOverThreeCandles) / (3.0 * interval)
        val volatilityPace = atrPctPerCandle / interval
        val expectedPace = (momentumPace * 0.65 + volatilityPace * 0.18)
            .coerceIn(0.01, 0.50)
        val eta = (targetGrossMovePct / expectedPace).coerceIn(1.0, 240.0)
        val label = when {
            eta <= 3.0 -> "FAST · 1–3m"
            eta <= 10.0 -> "QUICK · 3–10m"
            eta <= 30.0 -> "STANDARD · 10–30m"
            else -> "EXTENDED · 30m+"
        }
        return OpportunityTimeEstimate(expectedPace, eta, label)
    }

    /**
     * Higher net quality and reward/risk dominate. Faster expected time-to-target
     * is a tie-break/efficiency boost; it cannot rescue a poor-quality setup.
     */
    fun rankScore(
        qualityScore: Double,
        netRewardRisk: Double,
        expectedNetPct: Double,
        spreadPct: Double,
        estimatedMinutesToTarget: Double
    ): Double {
        if (listOf(
                qualityScore, netRewardRisk, expectedNetPct, spreadPct, estimatedMinutesToTarget
            ).any { !it.isFinite() } ||
            netRewardRisk <= 0.0 || expectedNetPct <= 0.0 ||
            spreadPct < 0.0 || estimatedMinutesToTarget <= 0.0
        ) return 0.0

        val quality = (qualityScore / 98.0).coerceIn(0.0, 1.0)
        val rewardRisk = ((netRewardRisk - 1.0) / 2.0).coerceIn(0.0, 1.0)
        val netReturn = (expectedNetPct / 0.70).coerceIn(0.0, 1.0)
        val liquidity = (1.0 - spreadPct / 0.08).coerceIn(0.0, 1.0)
        val speed = 1.0 / sqrt(1.0 + estimatedMinutesToTarget / 5.0)
        val qualityCore = quality * 0.42 + rewardRisk * 0.30 +
            netReturn * 0.18 + liquidity * 0.10
        return (qualityCore * (0.65 + 0.35 * speed) * 100.0).coerceIn(0.0, 100.0)
    }

    /** A one-minute trigger is only considered when the completed five-minute trend agrees. */
    fun isFiveMinuteTrendAligned(bars: List<OhlcCandle>, side: String): Boolean {
        if (side != "LONG" && side != "SHORT" || bars.size < 25) return false
        val closes = bars.map { it.close }
        if (closes.any { !it.isFinite() || it <= 0.0 }) return false
        val fast = ema(closes, 8)
        val slow = ema(closes, 21)
        val priorSlow = ema(closes.dropLast(2), 21)
        val last = closes.last()
        if (!fast.isFinite() || !slow.isFinite() || !priorSlow.isFinite()) return false
        return when (side) {
            // Fast EMA may soften during a pullback; the slower trend must remain intact.
            "LONG" -> fast > slow && slow >= priorSlow && last >= slow
            "SHORT" -> fast < slow && slow <= priorSlow && last <= slow
            else -> false
        }
    }

    private fun ema(values: List<Double>, period: Int): Double {
        if (values.size < period) return Double.NaN
        val alpha = 2.0 / (period + 1.0)
        var value = values.take(period).average()
        for (i in period until values.size) value = values[i] * alpha + value * (1.0 - alpha)
        return value
    }
}
