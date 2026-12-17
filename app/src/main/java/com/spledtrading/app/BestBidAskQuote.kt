package com.spledtrading.app

/** Fresh top-of-book data used to price a marketable entry rather than treating last-trade as a fill. */
internal data class BestBidAskQuote(
    val bidPrice: Double,
    val askPrice: Double,
    val updatedAtMs: Long
) {
    fun spreadPct(): Double? {
        if (!bidPrice.isFinite() || !askPrice.isFinite() ||
            bidPrice <= 0.0 || askPrice < bidPrice
        ) return null
        val mid = (bidPrice + askPrice) / 2.0
        val spread = (askPrice - bidPrice) / mid * 100.0
        return spread.takeIf { it.isFinite() && it >= 0.0 }
    }

    fun isFresh(nowMs: Long, maxAgeMs: Long = MAX_AGE_MS): Boolean =
        updatedAtMs > 0L && updatedAtMs <= nowMs &&
            nowMs - updatedAtMs <= maxAgeMs && maxAgeMs >= 0L

    fun entryQuotePrice(side: String): Double? {
        if (spreadPct() == null) return null
        return when (side) {
            "LONG" -> askPrice
            "SHORT" -> bidPrice
            else -> null
        }
    }

    /** Extra slippage on top of the executable bid/ask quote; spread is already in that quote. */
    fun estimatedEntryFillPrice(side: String, residualSlippageRate: Double): Double? {
        val quote = entryQuotePrice(side) ?: return null
        if (!residualSlippageRate.isFinite() || residualSlippageRate < 0.0 ||
            residualSlippageRate >= 0.1
        ) return null
        val fill = when (side) {
            "LONG" -> quote * (1.0 + residualSlippageRate)
            "SHORT" -> quote * (1.0 - residualSlippageRate)
            else -> return null
        }
        return fill.takeIf { it.isFinite() && it > 0.0 }
    }

    companion object {
        const val MAX_AGE_MS = 10_000L
    }
}
