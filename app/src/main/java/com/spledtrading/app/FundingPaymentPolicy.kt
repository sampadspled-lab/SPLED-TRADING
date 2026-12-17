package com.spledtrading.app

/** Funding settlement sign and exactly-once guard for the paper ledger. */
internal object FundingPaymentPolicy {
    fun isDue(nextFundingTimeMs: Long, lastAppliedTimeMs: Long, nowMs: Long): Boolean =
        nextFundingTimeMs > 0L && nowMs >= nextFundingTimeMs && lastAppliedTimeMs < nextFundingTimeMs

    /** Positive funding: longs pay and shorts receive. Negative funding reverses the direction. */
    fun paymentInr(side: String, positionNotionalInr: Double, fundingRate: Double): Double? {
        if (!positionNotionalInr.isFinite() || positionNotionalInr < 0.0 ||
            !fundingRate.isFinite()
        ) return null
        val direction = when (side) {
            "LONG" -> -1.0
            "SHORT" -> 1.0
            else -> return null
        }
        return (direction * positionNotionalInr * fundingRate).takeIf { it.isFinite() }
    }
}
