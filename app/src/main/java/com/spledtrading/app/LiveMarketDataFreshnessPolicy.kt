package com.spledtrading.app

/** Prevents persisted WebSocket values from being presented as live after the stream goes quiet. */
internal object LiveMarketDataFreshnessPolicy {
    const val MAX_LIVE_AGE_MS = 5_000L

    fun isFresh(updatedAtMs: Long, nowMs: Long, maxAgeMs: Long = MAX_LIVE_AGE_MS): Boolean =
        updatedAtMs > 0L &&
            updatedAtMs <= nowMs &&
            maxAgeMs >= 0L &&
            nowMs - updatedAtMs <= maxAgeMs
}
