package com.spledtrading.app

/** Final UI-side veto so a once-valid signal cannot remain actionable after its quote moves. */
internal object SignalDisplayFreshnessPolicy {
    // The 1m confirmation is a scan-time check; force a rescan after one minute.
    const val MAX_ACTIONABLE_SIGNAL_AGE_MS = 60_000L
    fun isActionable(
        side: String,
        sourceCandleCloseTimeMs: Long,
        entry: Double,
        stop: Double,
        target: Double,
        livePrice: Double,
        livePriceUpdatedAtMs: Long,
        markPrice: Double?,
        markUpdatedAtMs: Long,
        localNowMs: Long,
        exchangeNowMs: Long
    ): Boolean {
        if (!SignalFreshnessPolicy.isFresh(sourceCandleCloseTimeMs, exchangeNowMs, MAX_ACTIONABLE_SIGNAL_AGE_MS)) return false
        if (!LiveMarketDataFreshnessPolicy.isFresh(livePriceUpdatedAtMs, localNowMs)) return false
        if (!SignalFreshnessPolicy.isEntryDriftAcceptable(entry, livePrice)) return false
        if (!SignalFreshnessPolicy.isPriceInsidePlan(side, livePrice, stop, target)) return false
        if (markPrice == null) return false
        if (!LiveMarketDataFreshnessPolicy.isFresh(markUpdatedAtMs, localNowMs)) return false
        if (!SignalFreshnessPolicy.isEntryDriftAcceptable(entry, markPrice)) return false
        if (!SignalFreshnessPolicy.isPriceInsidePlan(side, markPrice, stop, target)) return false
        return true
    }
}
