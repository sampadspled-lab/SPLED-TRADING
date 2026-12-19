package com.spledtrading.app

/** Deterministic paper exits based on the exchange mark price and elapsed holding time. */
internal enum class PaperExitTrigger {
    STRUCTURAL_STOP,
    PRICE_TARGET,
    MINIMUM_PROFIT_LOCK,
    MAX_HOLD_TIME
}

internal object PaperExitDecisionPolicy {
    const val MAX_HOLDING_TIME_MS = 60L * 60L * 1_000L

    fun decide(
        side: String,
        markPrice: Double,
        structuralStop: Double,
        plannedTarget: Double,
        minimumProfitTarget: Double? = null,
        minimumProfitArmed: Boolean = false,
        openedAtMs: Long? = null,
        nowMs: Long = 0L,
        maxHoldingTimeMs: Long = MAX_HOLDING_TIME_MS
    ): PaperExitTrigger? {
        if (side != "LONG" && side != "SHORT") return null
        if (!markPrice.isFinite() || markPrice <= 0.0) return null

        val validPricePlan = structuralStop.isFinite() && structuralStop > 0.0 &&
            plannedTarget.isFinite() && plannedTarget > 0.0 &&
            (if (side == "LONG") structuralStop < plannedTarget else structuralStop > plannedTarget)

        if (validPricePlan) {
            when (side) {
                "LONG" -> {
                    if (markPrice <= structuralStop) return PaperExitTrigger.STRUCTURAL_STOP
                    if (markPrice >= plannedTarget) return PaperExitTrigger.PRICE_TARGET
                }
                "SHORT" -> {
                    if (markPrice >= structuralStop) return PaperExitTrigger.STRUCTURAL_STOP
                    if (markPrice <= plannedTarget) return PaperExitTrigger.PRICE_TARGET
                }
            }
        }

        val validProfitFloor = minimumProfitTarget?.let { floor ->
            floor.isFinite() && floor > 0.0 && validPricePlan &&
                (if (side == "LONG") structuralStop < floor && floor < plannedTarget
                 else plannedTarget < floor && floor < structuralStop)
        } == true

        if (minimumProfitArmed && validProfitFloor) {
            when (side) {
                "LONG" -> if (markPrice <= minimumProfitTarget!!) {
                    return PaperExitTrigger.MINIMUM_PROFIT_LOCK
                }
                "SHORT" -> if (markPrice >= minimumProfitTarget!!) {
                    return PaperExitTrigger.MINIMUM_PROFIT_LOCK
                }
            }
        }

        if (openedAtMs != null && openedAtMs > 0L && nowMs >= openedAtMs &&
            maxHoldingTimeMs > 0L && nowMs - openedAtMs >= maxHoldingTimeMs
        ) {
            return PaperExitTrigger.MAX_HOLD_TIME
        }
        return null
    }
}
