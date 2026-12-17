package com.spledtrading.app

/** Price-driven exits with a hard short-horizon timeout for paper positions. */
internal object PaperExitPolicy {
    const val MAX_HOLDING_TIME_MS = 15L * 60L * 1_000L

    fun closeReason(
        side: String,
        lastPrice: Double,
        stop: Double,
        target: Double,
        netPnl: Double,
        openedAtMs: Long = 0L,
        nowMs: Long = 0L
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

        // Price invalidation and target execution take priority over timeout.
        if (stopHit) return "Protective structural stop · invalidation"
        if (targetHit && netPnl > 0.0) return "Net take-profit target reached"

        if (openedAtMs > 0L && nowMs >= openedAtMs &&
            nowMs - openedAtMs >= MAX_HOLDING_TIME_MS
        ) return "Maximum 15-minute holding time reached"

        return null
    }
}
