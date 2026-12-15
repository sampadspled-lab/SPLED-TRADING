package com.spledtrading.app

import kotlin.math.abs

/**
 * Execution-safety checks for fresh one-minute signals targeting a five-minute horizon.
 * These checks do not change indicator values, vote counts, score weights or signal direction.
 */
internal object SignalFreshnessPolicy {
    const val MAX_SIGNAL_AGE_MS = 2L * 60L * 1000L
    const val MAX_ENTRY_DRIFT_PCT = 0.15

    fun isCandleClosed(closeTimeMs: Long, nowMs: Long, safetyLagMs: Long = 500L): Boolean =
        closeTimeMs > 0L && closeTimeMs < nowMs - safetyLagMs

    fun isFresh(closeTimeMs: Long, nowMs: Long, maxAgeMs: Long = MAX_SIGNAL_AGE_MS): Boolean =
        closeTimeMs > 0L && closeTimeMs <= nowMs &&
            nowMs - closeTimeMs <= maxAgeMs

    fun signalKey(symbol: String, closeTimeMs: Long): String? {
        val normalized = symbol.trim().uppercase()
        if (normalized.isBlank() || closeTimeMs <= 0L) return null
        return "$normalized|$closeTimeMs"
    }

    fun isEntryDriftAcceptable(
        referenceEntry: Double,
        livePrice: Double,
        maxDriftPct: Double = MAX_ENTRY_DRIFT_PCT
    ): Boolean {
        if (!referenceEntry.isFinite() || !livePrice.isFinite() ||
            referenceEntry <= 0.0 || livePrice <= 0.0 ||
            !maxDriftPct.isFinite() || maxDriftPct < 0.0
        ) return false
        val driftPct = abs(livePrice - referenceEntry) / referenceEntry * 100.0
        return driftPct <= maxDriftPct + 1e-9
    }

    fun isPriceInsidePlan(side: String, livePrice: Double, stop: Double, target: Double): Boolean {
        if (!livePrice.isFinite() || !stop.isFinite() || !target.isFinite() ||
            livePrice <= 0.0 || stop <= 0.0 || target <= 0.0
        ) return false
        return when (side) {
            "LONG" -> stop < livePrice && livePrice < target
            "SHORT" -> target < livePrice && livePrice < stop
            else -> false
        }
    }

    fun riskAmount(entry: Double, stop: Double, side: String, quantity: Double): Double? {
        if (!entry.isFinite() || !stop.isFinite() || !quantity.isFinite() ||
            entry <= 0.0 || stop <= 0.0 || quantity <= 0.0
        ) return null
        val distance = when (side) {
            "LONG" -> entry - stop
            "SHORT" -> stop - entry
            else -> return null
        }
        if (!distance.isFinite() || distance <= 0.0) return null
        val risk = distance * quantity
        return risk.takeIf { it.isFinite() && it > 0.0 }
    }
}
