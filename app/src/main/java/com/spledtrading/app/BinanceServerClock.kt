package com.spledtrading.app

import kotlin.math.abs

/**
 * Converts device wall-clock time into Binance exchange time.
 *
 * Candle closure, signal expiry and funding settlement timestamps must use the
 * same clock basis as Binance. The scanner refreshes this offset at the start
 * of every scan; if the sample is slow or implausible, the scan fails closed.
 */
internal object BinanceServerClock {
    const val MAX_SAMPLE_LATENCY_MS = 5_000L
    const val MAX_ABSOLUTE_OFFSET_MS = 86_400_000L

    @Volatile private var offsetMs: Long = 0L
    @Volatile private var synchronized: Boolean = false

    fun synchronize(serverTimeMs: Long, requestStartedAtMs: Long, responseReceivedAtMs: Long): Boolean {
        if (serverTimeMs <= 0L || requestStartedAtMs <= 0L || responseReceivedAtMs < requestStartedAtMs) {
            return false
        }
        val latency = responseReceivedAtMs - requestStartedAtMs
        if (latency > MAX_SAMPLE_LATENCY_MS) return false
        val midpoint = requestStartedAtMs + latency / 2L
        val candidateOffset = serverTimeMs - midpoint
        if (abs(candidateOffset.toDouble()) > MAX_ABSOLUTE_OFFSET_MS.toDouble()) return false

        offsetMs = candidateOffset
        synchronized = true
        return true
    }

    fun isSynchronized(): Boolean = synchronized

    fun offsetMs(): Long = offsetMs

    fun nowMs(localNowMs: Long = System.currentTimeMillis()): Long =
        localNowMs + if (synchronized) offsetMs else 0L

    fun toExchangeTime(localTimestampMs: Long): Long =
        localTimestampMs + if (synchronized) offsetMs else 0L

    internal fun resetForTest() {
        offsetMs = 0L
        synchronized = false
    }
}
