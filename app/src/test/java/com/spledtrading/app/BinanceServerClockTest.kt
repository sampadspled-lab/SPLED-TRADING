package com.spledtrading.app

import org.junit.After
import org.junit.Assert.*
import org.junit.Test

class BinanceServerClockTest {
    @After fun resetClock() {
        BinanceServerClock.resetForTest()
    }

    @Test fun usesRoundTripMidpointToEstimateServerOffset() {
        val accepted = BinanceServerClock.synchronize(
            serverTimeMs = 1_000_750L,
            requestStartedAtMs = 1_000_000L,
            responseReceivedAtMs = 1_000_500L
        )
        assertTrue(accepted)
        assertTrue(BinanceServerClock.isSynchronized())
        assertEquals(500L, BinanceServerClock.offsetMs())
        assertEquals(1_002_000L, BinanceServerClock.nowMs(1_001_500L))
        assertEquals(1_002_000L, BinanceServerClock.toExchangeTime(1_001_500L))
    }

    @Test fun rejectsSlowOrImplausibleClockSamples() {
        assertFalse(BinanceServerClock.synchronize(
            serverTimeMs = 1_000_000L,
            requestStartedAtMs = 1_000_000L,
            responseReceivedAtMs = 1_006_000L
        ))
        assertFalse(BinanceServerClock.isSynchronized())
        assertFalse(BinanceServerClock.synchronize(
            serverTimeMs = 100_000_000L,
            requestStartedAtMs = 1_000_000L,
            responseReceivedAtMs = 1_000_100L
        ))
        assertFalse(BinanceServerClock.isSynchronized())
    }

    @Test fun invalidClockSamplesDoNotOverwritePreviouslyValidOffset() {
        assertTrue(BinanceServerClock.synchronize(1_000_100L, 1_000_000L, 1_000_100L))
        assertEquals(50L, BinanceServerClock.offsetMs())
        assertFalse(BinanceServerClock.synchronize(2_000_000L, 1_000_000L, 1_006_000L))
        assertEquals(50L, BinanceServerClock.offsetMs())
        assertEquals(1_000_150L, BinanceServerClock.nowMs(1_000_100L))
    }
}
