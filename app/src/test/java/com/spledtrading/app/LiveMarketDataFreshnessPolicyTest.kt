package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class LiveMarketDataFreshnessPolicyTest {
    @Test fun acceptsRecentTickAndExactBoundary() {
        val now = 100_000L
        assertTrue(LiveMarketDataFreshnessPolicy.isFresh(now, now))
        assertTrue(LiveMarketDataFreshnessPolicy.isFresh(
            now - LiveMarketDataFreshnessPolicy.MAX_LIVE_AGE_MS, now
        ))
    }

    @Test fun rejectsOldFutureAndMissingTimestamp() {
        val now = 100_000L
        assertFalse(LiveMarketDataFreshnessPolicy.isFresh(now - 5_001L, now))
        assertFalse(LiveMarketDataFreshnessPolicy.isFresh(now + 1L, now))
        assertFalse(LiveMarketDataFreshnessPolicy.isFresh(0L, now))
    }
}
