package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class SignalDisplayFreshnessPolicyTest {
    @Test fun currentPriceInsidePlanKeepsSignalActionable() {
        val now = 1_000_000L
        assertTrue(SignalDisplayFreshnessPolicy.isActionable(
            "LONG", now - 60_000L, 100.0, 99.0, 101.0,
            100.05, now, 100.04, now, now, now
        ))
    }

    @Test fun staleTickExpiredCandleDriftAndPassedTargetAreRejected() {
        val now = 1_000_000L
        assertFalse(SignalDisplayFreshnessPolicy.isActionable(
            "LONG", now - 60_000L, 100.0, 99.0, 101.0,
            100.05, now - 5_001L, null, 0L, now, now
        ))
        assertFalse(SignalDisplayFreshnessPolicy.isActionable(
            "LONG", now - 10L * 60L * 1000L, 100.0, 99.0, 101.0,
            100.05, now, null, 0L, now, now
        ))
        assertFalse(SignalDisplayFreshnessPolicy.isActionable(
            "LONG", now - 60_000L, 100.0, 99.0, 101.0,
            100.25, now, null, 0L, now, now
        ))
        assertFalse(SignalDisplayFreshnessPolicy.isActionable(
            "LONG", now - 60_000L, 100.0, 99.0, 101.0,
            101.0, now, null, 0L, now, now
        ))
    }

    @Test fun scanTimeOneMinuteConfirmationExpiresAfterSixtySeconds() {
        val now = 1_000_000L
        assertTrue(SignalDisplayFreshnessPolicy.isActionable(
            "LONG", now - 60_000L, 100.0, 99.0, 101.0,
            100.02, now, 100.02, now, now, now
        ))
        assertFalse(SignalDisplayFreshnessPolicy.isActionable(
            "LONG", now - 60_001L, 100.0, 99.0, 101.0,
            100.02, now, 100.02, now, now, now
        ))
    }

    @Test fun staleOrInvalidMarkPriceAlsoRejects() {
        val now = 1_000_000L
        assertFalse(SignalDisplayFreshnessPolicy.isActionable(
            "SHORT", now - 60_000L, 100.0, 101.0, 99.0,
            99.95, now, 101.1, now, now, now
        ))
        assertFalse(SignalDisplayFreshnessPolicy.isActionable(
            "SHORT", now - 60_000L, 100.0, 101.0, 99.0,
            99.95, now, 99.95, now - 5_001L, now, now
        ))
    }
}
