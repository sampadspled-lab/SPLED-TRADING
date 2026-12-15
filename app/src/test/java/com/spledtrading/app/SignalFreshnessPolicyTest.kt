package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class SignalFreshnessPolicyTest {
    @Test fun formingCandleIsNeverAcceptedAsClosed() {
        val now = 1_000_000L
        assertFalse(SignalFreshnessPolicy.isCandleClosed(now + 60_000L, now))
        assertFalse(SignalFreshnessPolicy.isCandleClosed(now - 200L, now))
        assertTrue(SignalFreshnessPolicy.isCandleClosed(now - 1_000L, now))
    }

    @Test fun oneMinuteSignalMayAgeDuringDeepScanButRemainsBounded() {
        val now = 2_000_000L
        assertTrue(SignalFreshnessPolicy.isFresh(now - 1_000L, now))
        assertEquals(5L * 60L * 1000L, SignalFreshnessPolicy.MAX_SIGNAL_AGE_MS)
        assertTrue(SignalFreshnessPolicy.isFresh(now - 4L * 60L * 1000L, now))
        assertFalse(SignalFreshnessPolicy.isFresh(now - SignalFreshnessPolicy.MAX_SIGNAL_AGE_MS - 1L, now))
        assertFalse(SignalFreshnessPolicy.isFresh(now + 1L, now))
        assertFalse(SignalFreshnessPolicy.isFresh(0L, now))
    }

    @Test fun signalKeyIsStablePerSymbolAndClosedCandle() {
        assertEquals("BTCUSDT|12345", SignalFreshnessPolicy.signalKey(" btcusdt ", 12345L))
        assertNotEquals(
            SignalFreshnessPolicy.signalKey("BTCUSDT", 12345L),
            SignalFreshnessPolicy.signalKey("BTCUSDT", 12346L)
        )
        assertNull(SignalFreshnessPolicy.signalKey("BTCUSDT", 0L))
        assertNull(SignalFreshnessPolicy.signalKey(" ", 12345L))
    }

    @Test fun liveEntryMustRemainCloseToOriginalSignalReference() {
        assertTrue(SignalFreshnessPolicy.isEntryDriftAcceptable(100.0, 100.10))
        assertTrue(SignalFreshnessPolicy.isEntryDriftAcceptable(100.0, 99.85))
        assertFalse(SignalFreshnessPolicy.isEntryDriftAcceptable(100.0, 100.16))
        assertFalse(SignalFreshnessPolicy.isEntryDriftAcceptable(0.0, 100.0))
    }

    @Test fun livePriceMustRemainBetweenInvalidationAndTarget() {
        assertTrue(SignalFreshnessPolicy.isPriceInsidePlan("LONG", 100.0, 99.0, 101.0))
        assertFalse(SignalFreshnessPolicy.isPriceInsidePlan("LONG", 98.9, 99.0, 101.0))
        assertFalse(SignalFreshnessPolicy.isPriceInsidePlan("LONG", 101.0, 99.0, 101.0))
        assertTrue(SignalFreshnessPolicy.isPriceInsidePlan("SHORT", 100.0, 101.0, 99.0))
        assertFalse(SignalFreshnessPolicy.isPriceInsidePlan("SHORT", 101.1, 101.0, 99.0))
        assertFalse(SignalFreshnessPolicy.isPriceInsidePlan("BUY", 100.0, 99.0, 101.0))
    }

    @Test fun paperRiskRequiresStopOnCorrectSide() {
        assertEquals(2.0, SignalFreshnessPolicy.riskAmount(100.0, 98.0, "LONG", 1.0)!!, 1e-9)
        assertEquals(2.0, SignalFreshnessPolicy.riskAmount(100.0, 102.0, "SHORT", 1.0)!!, 1e-9)
        assertNull(SignalFreshnessPolicy.riskAmount(100.0, 101.0, "LONG", 1.0))
        assertNull(SignalFreshnessPolicy.riskAmount(100.0, 99.0, "SHORT", 1.0))
    }
}
