package com.spledtrading.app

/**
 * Ranks already-valid signals by how small the target is relative to the engine's
 * estimated gross movement capacity. It is a relative speed proxy, not a time forecast.
 */
internal object FastTargetPriorityPolicy {
    fun targetEffortRatio(targetGrossPct: Double, expectedGrossMovePct: Double): Double? {
        if (!targetGrossPct.isFinite() || targetGrossPct <= 0.0 ||
            !expectedGrossMovePct.isFinite() || expectedGrossMovePct <= 0.0
        ) return null
        return (targetGrossPct / expectedGrossMovePct).takeIf { it.isFinite() && it > 0.0 }
    }

    fun rank(signals: List<Signal>): List<Signal> =
        signals.sortedWith(
            compareBy<Signal> {
                targetEffortRatio(it.targetGrossPct, it.expectedGrossMovePct)
                    ?: Double.POSITIVE_INFINITY
            }.thenByDescending { it.score }
                .thenByDescending { it.baseScore }
        )
}
