package com.spledtrading.app

/** Price-driven exits with a minimum-profit retracement lock and a 15-minute timeout. */
internal object PaperExitPolicy {
    const val MAX_HOLDING_TIME_MS = 15L * 60L * 1_000L
    /** Arm only after the actual fee/slippage-adjusted net-profit floor was reached. */
    fun decideMinimumProfitArmed(
        side: String,
        peakMark: Double,
        minimumProfitFloor: Double?
    ): Boolean {
        if (!peakMark.isFinite() || peakMark <= 0.0 ||
            minimumProfitFloor == null || !minimumProfitFloor.isFinite() ||
            minimumProfitFloor <= 0.0
        ) return false
        return when (side) {
            "LONG" -> peakMark >= minimumProfitFloor
            "SHORT" -> peakMark <= minimumProfitFloor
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
        // Exit when the planned price target is touched even if accumulated funding
        // makes realised net P&L lower than expected; do not let a reached target reverse.
        if (targetHit) return "Planned price target reached · funding-adjusted P&L recorded"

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
