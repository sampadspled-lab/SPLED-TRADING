package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class PaperExitPolicyTest {
    @Test fun longPositionClosesAtPlannedTargetOrProtectiveStop() {
        assertNull(PaperExitPolicy.closeReason("LONG", 100.5, 99.0, 101.0, 2.0))
        assertEquals("Planned price target reached · funding-adjusted P&L recorded",
            PaperExitPolicy.closeReason("LONG", 101.0, 99.0, 101.0, 1.0))
        assertEquals("Protective structural stop · invalidation",
            PaperExitPolicy.closeReason("LONG", 99.0, 99.0, 101.0, -2.0))
    }

    @Test fun shortPositionUsesTheOppositePriceDirection() {
        assertNull(PaperExitPolicy.closeReason("SHORT", 99.5, 101.0, 99.0, 2.0))
        assertEquals("Planned price target reached · funding-adjusted P&L recorded",
            PaperExitPolicy.closeReason("SHORT", 99.0, 101.0, 99.0, 1.0))
        assertEquals("Protective structural stop · invalidation",
            PaperExitPolicy.closeReason("SHORT", 101.0, 101.0, 99.0, -2.0))
    }

    @Test fun plannedTargetClosesEvenWhenFundingMakesNetPnlNonPositive() {
        assertEquals(
            "Planned price target reached · funding-adjusted P&L recorded",
            PaperExitPolicy.closeReason("LONG", 101.0, 99.0, 101.0, -0.05)
        )
    }

    @Test fun invalidMarketValuesFailClosed() {
        assertNull(PaperExitPolicy.closeReason("LONG", Double.NaN, 99.0, 101.0, 1.0))
        assertNull(PaperExitPolicy.closeReason("UNKNOWN", 100.0, 99.0, 101.0, 1.0))
    }

    @Test fun closesAtExactlyFifteenMinutesWhenNoPriceExitHasTriggered() {
        val opened = 10_000L
        val before = opened + PaperExitPolicy.MAX_HOLDING_TIME_MS - 1L
        val atLimit = opened + PaperExitPolicy.MAX_HOLDING_TIME_MS
        assertNull(PaperExitPolicy.closeReason("LONG", 100.0, 99.0, 101.0, -5.0, opened, before))
        assertEquals("Maximum 15-minute holding time reached",
            PaperExitPolicy.closeReason("LONG", 100.0, 99.0, 101.0, -5.0, opened, atLimit))
    }

    @Test fun stopAndTargetKeepPriorityOverFifteenMinuteTimeout() {
        val opened = 10_000L
        val atLimit = opened + PaperExitPolicy.MAX_HOLDING_TIME_MS
        assertEquals("Protective structural stop · invalidation",
            PaperExitPolicy.closeReason("SHORT", 102.0, 101.0, 99.0, -3.0, opened, atLimit))
        assertEquals("Planned price target reached · funding-adjusted P&L recorded",
            PaperExitPolicy.closeReason("LONG", 101.0, 99.0, 101.0, 1.0, opened, atLimit))
    }

    @Test fun minimumProfitLockArmsOnlyAfterFeeAdjustedNetFloorWasReached() {
        assertFalse(PaperExitPolicy.decideMinimumProfitArmed("LONG", 100.19, 100.20))
        assertTrue(PaperExitPolicy.decideMinimumProfitArmed("LONG", 100.20, 100.20))
        assertFalse(PaperExitPolicy.decideMinimumProfitArmed("SHORT", 99.81, 99.80))
        assertTrue(PaperExitPolicy.decideMinimumProfitArmed("SHORT", 99.80, 99.80))
        assertFalse(PaperExitPolicy.decideMinimumProfitArmed("LONG", 100.30, null))
    }

    @Test fun minimumProfitLockClosesOnlyOnRetracementWithPositiveNetPnl() {
        assertNull(PaperExitPolicy.closeReason(
            "LONG", 100.14, 99.0, 101.0, 0.15,
            minimumProfitFloor = 100.15, minimumProfitArmed = false
        ))
        assertEquals("Minimum net profit lock · net floor protected",
            PaperExitPolicy.closeReason(
                "LONG", 100.14, 99.0, 101.0, 0.15,
                minimumProfitFloor = 100.15, minimumProfitArmed = true
            ))
        assertNull(PaperExitPolicy.closeReason(
            "LONG", 100.14, 99.0, 101.0, -0.01,
            minimumProfitFloor = 100.15, minimumProfitArmed = true
        ))
        assertEquals("Minimum net profit lock · net floor protected",
            PaperExitPolicy.closeReason(
                "SHORT", 99.86, 101.0, 99.0, 0.15,
                minimumProfitFloor = 99.85, minimumProfitArmed = true
            ))
    }

    @Test fun invalidOrFutureOpenTimesCannotTriggerTimeout() {
        assertNull(PaperExitPolicy.closeReason("LONG", 100.0, 99.0, 101.0, -1.0, 0L, 1_000_000L))
        assertNull(PaperExitPolicy.closeReason("LONG", 100.0, 99.0, 101.0, -1.0, 20_000L, 10_000L))
    }
}
