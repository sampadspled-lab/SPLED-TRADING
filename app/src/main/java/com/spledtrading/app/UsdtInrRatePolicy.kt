package com.spledtrading.app

/** Validates a daily USD/INR reference rate before paper-account conversion. */
internal object UsdtInrRatePolicy {
    const val FALLBACK_RATE = 92.27
    const val MIN_VALID_RATE = 50.0
    const val MAX_VALID_RATE = 150.0

    fun isValid(rate: Double): Boolean =
        rate.isFinite() && rate in MIN_VALID_RATE..MAX_VALID_RATE
}
