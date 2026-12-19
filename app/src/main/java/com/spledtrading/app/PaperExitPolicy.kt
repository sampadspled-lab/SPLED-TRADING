package com.spledtrading.app

/** Price-driven paper exits only. Elapsed holding time is deliberately not an input. */
internal object PaperExitPolicy {
    fun closeReason(
        side: String,
        lastPrice: Double,
        stop: Double,
        target: Double,
        netPnl: Double
    ): String? {
        if (!lastPrice.isFinite() || lastPrice <= 0.0 ||
            !stop.isFinite() || stop <= 0.0 ||
            !target.isFinite() || target <= 0.0 ||
            !netPnl.isFinite()
        ) return null

        val stopHit: Boolean
        val targetHit: Boolean
        when (side) {
            "LONG" -> {
                stopHit = lastPrice <= stop
                targetHit = lastPrice >= target
            }
            "SHORT" -> {
                stopHit = lastPrice >= stop
                targetHit = lastPrice <= target
            }
            else -> return null
        }

        return when {
            stopHit -> "Protective structural stop · invalidation"
            targetHit && netPnl > 0.0 -> "Net take-profit target reached"
            else -> null
        }
    }
}
