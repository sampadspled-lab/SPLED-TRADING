package com.spledtrading.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class FalseSignalGuardTest {
    @Test fun cleanTrendAlignedSignalIsLowRisk() {
        val result = FalseSignalGuard.assess("LONG", 1.2, 2.0, 65.0, "BULL")
        assertEquals(0, result.score)
        assertEquals("LOW", result.level)
        assertFalse(result.shouldBlockPaperEntry)
    }

    @Test fun oneWarningIsWatchNotBlock() {
        val result = FalseSignalGuard.assess("LONG", 1.2, 6.0, 65.0, "BULL")
        assertEquals(1, result.score)
        assertEquals("WATCH", result.level)
        assertFalse(result.shouldBlockPaperEntry)
    }

    @Test fun twoIndependentWarningsBlockPaperEntry() {
        val result = FalseSignalGuard.assess("LONG", 2.4, 6.0, 65.0, "BULL")
        assertEquals(2, result.score)
        assertEquals("HIGH", result.level)
        assertTrue(result.shouldBlockPaperEntry)
    }

    @Test fun rsiExhaustionIsSideSpecific() {
        val longExhaustion = FalseSignalGuard.assess("LONG", 1.2, 2.0, 81.0, "BULL")
        val shortExhaustion = FalseSignalGuard.assess("SHORT", 1.2, 2.0, 19.0, "BEAR")
        val wrongSideExtreme = FalseSignalGuard.assess("SHORT", 1.2, 2.0, 81.0, "BEAR")
        assertEquals(1, longExhaustion.score)
        assertEquals(1, shortExhaustion.score)
        assertEquals(0, wrongSideExtreme.score)
    }

    @Test fun onlyOppositeBtcTrendAddsCounterTrendFlag() {
        assertEquals(1, FalseSignalGuard.assess("LONG", 1.2, 2.0, 65.0, "BEAR").score)
        assertEquals(0, FalseSignalGuard.assess("LONG", 1.2, 2.0, 65.0, "SIDEWAYS").score)
        assertEquals(0, FalseSignalGuard.assess("LONG", 1.2, 2.0, 65.0, "UNKNOWN").score)
    }
}
