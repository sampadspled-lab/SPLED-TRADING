package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class ExchangeClockPolicyTest {
    @Test fun offsetUsesRequestMidpoint() {
        assertEquals(250L, ExchangeClockPolicy.offsetMs(10_500L, 10_000L, 10_500L))
    }

    @Test fun rejectsMissingInvalidOrSlowClockSamples() {
        assertNull(ExchangeClockPolicy.offsetMs(0L, 10_000L, 10_100L))
        assertNull(ExchangeClockPolicy.offsetMs(10_100L, 0L, 10_100L))
        assertNull(ExchangeClockPolicy.offsetMs(10_100L, 10_200L, 10_100L))
        assertNull(ExchangeClockPolicy.offsetMs(20_000L, 10_000L, 15_001L))
    }

    @Test fun rejectsImplausibleClockOffsets() {
        assertNull(ExchangeClockPolicy.offsetMs(10_000L + ExchangeClockPolicy.MAX_ABSOLUTE_OFFSET_MS + 1L, 10_000L, 10_000L))
    }
}
