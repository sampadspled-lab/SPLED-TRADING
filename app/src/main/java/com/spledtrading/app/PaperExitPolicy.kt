package com.spledtrading.app

/** Price-driven exits with a minimum-profit retracement lock and a 15-minute timeout. */
internal object PaperExitPolicy {
    const val MAX_HOLDING_TIME_MS = 15L * 60L * 1_000L
    const val MINIMUM_PROFIT_ARM_GROSS_PCT = 0.30

    fun decideMinimumProfitArmed(side: String, entryFill: Double, peakMark: Double): Boolean {
        if (!entryFill.isFinite() || entryFill <= 0.0 || !peakMark.isFinite() || peakMark <= 0.0) return false
        return when (side) {
            "LONG" -> peakMark >= entryFill * (1.0 + MINIMUM_PROFIT_ARM_GROSS_PCT / 100.0)
            "SHORT" -> peakMark <= entryFill * (1.0 - MINIMUM_PROFIT_ARM_GROSS_PCT / 100.0)
            else -> false
        }
    }

    fun closeReason(
        side: String,
        lastPrice: Double,
        stop: Double,
        target: Double,
        netPnl: Double,
        openedAtMs: Long = 0L,
        nowMs: Long = 0L,
        minimumProfitFloor: Double? = null,
        minimumProfitArmed: Boolean = false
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

        // Structural invalidation and the full planned target have priority.
        if (stopHit) return "Protective structural stop · invalidation"
        if (targetHit && netPnl > 0.0) return "Net take-profit target reached"

        val validProfitFloor = minimumProfitFloor?.let { floor ->
            floor.isFinite() && floor > 0.0 &&
                (if (side == "LONG") stop < floor && floor < target
                 else target < floor && floor < stop)
        } == true
        if (minimumProfitArmed && validProfitFloor) {
            val lockHit = if (side == "LONG") lastPrice <= minimumProfitFloor!!
                else lastPrice >= minimumProfitFloor!!
            if (lockHit && netPnl > 0.0) return "Minimum net profit lock · +0.30% gross was reached"
        }

        if (openedAtMs > 0L && nowMs >= openedAtMs &&
            nowMs - openedAtMs >= MAX_HOLDING_TIME_MS
        ) return "Maximum 15-minute holding time reached"

        return null
    }
}
