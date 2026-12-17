package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class PositionHoldPolicyTest {
    @Test fun expiresAtFifteenMinutes() {
        val opened = 1_000_000L
        assertFalse(PositionHoldPolicy.isExpired(opened, opened + PositionHoldPolicy.MAX_HOLD_MS - 1L))
        assertTrue(PositionHoldPolicy.isExpired(opened, opened + PositionHoldPolicy.MAX_HOLD_MS))
        assertTrue(PositionHoldPolicy.isExpired(opened, opened + PositionHoldPolicy.MAX_HOLD_MS + 1L))
    }

    @Test fun rejectsMissingOrFutureOpeningTimes() {
        assertFalse(PositionHoldPolicy.isExpired(0L, 2_000_000L))
        assertFalse(PositionHoldPolicy.isExpired(2_000_000L, 1_999_999L))
    }
}
