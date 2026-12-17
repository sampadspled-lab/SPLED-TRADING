package com.spledtrading.app

/** Computes a bounded Binance-server clock offset using the request midpoint. */
internal object ExchangeClockPolicy {
    const val MAX_ROUND_TRIP_MS = 5_000L
    const val MAX_ABSOLUTE_OFFSET_MS = 24L * 60L * 60L * 1000L

    fun offsetMs(serverTimeMs: Long, requestStartedAtMs: Long, requestFinishedAtMs: Long): Long? {
        if (serverTimeMs <= 0L || requestStartedAtMs <= 0L || requestFinishedAtMs < requestStartedAtMs) return null
        val roundTrip = requestFinishedAtMs - requestStartedAtMs
        if (roundTrip > MAX_ROUND_TRIP_MS) return null
        val midpoint = requestStartedAtMs + roundTrip / 2L
        val offset = serverTimeMs - midpoint
        if (offset < -MAX_ABSOLUTE_OFFSET_MS || offset > MAX_ABSOLUTE_OFFSET_MS) return null
        return offset
    }
}
