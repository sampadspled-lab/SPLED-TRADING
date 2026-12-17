package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class PaperExitDecisionPolicyTest {
    @Test fun longStopHasPriorityAndLongTargetClosesWhenTouched() {
        assertEquals(
            PaperExitTrigger.STRUCTURAL_STOP,
            PaperExitDecisionPolicy.decide("LONG", 98.9, 99.0, 101.0)
        )
        assertEquals(
            PaperExitTrigger.PRICE_TARGET,
            PaperExitDecisionPolicy.decide("LONG", 101.0, 99.0, 101.0)
        )
    }

    @Test fun shortStopHasPriorityAndShortTargetClosesWhenTouched() {
        assertEquals(
            PaperExitTrigger.STRUCTURAL_STOP,
            PaperExitDecisionPolicy.decide("SHORT", 101.1, 101.0, 99.0)
        )
        assertEquals(
            PaperExitTrigger.PRICE_TARGET,
            PaperExitDecisionPolicy.decide("SHORT", 99.0, 101.0, 99.0)
        )
    }

    @Test fun noExitOccursInsideTheStructuralPlan() {
        assertNull(PaperExitDecisionPolicy.decide("LONG", 100.0, 99.0, 101.0))
        assertNull(PaperExitDecisionPolicy.decide("SHORT", 100.0, 101.0, 99.0))
    }

    @Test fun malformedPlansCannotTriggerAnExit() {
        assertNull(PaperExitDecisionPolicy.decide("BUY", 100.0, 99.0, 101.0))
        assertNull(PaperExitDecisionPolicy.decide("LONG", Double.NaN, 99.0, 101.0))
        assertNull(PaperExitDecisionPolicy.decide("LONG", 100.0, 101.0, 99.0))
        assertNull(PaperExitDecisionPolicy.decide("SHORT", 100.0, 99.0, 101.0))
    }

    @Test fun profitFloorClosesOnlyAfterItWasReachedAndThenRetraced() {
        assertNull(PaperExitDecisionPolicy.decide(
            "LONG", 100.45, 99.0, 101.0,
            minimumProfitTarget = 100.40, minimumProfitArmed = false
        ))
        assertNull(PaperExitDecisionPolicy.decide(
            "LONG", 100.45, 99.0, 101.0,
            minimumProfitTarget = 100.40, minimumProfitArmed = true
        ))
        assertEquals(
            PaperExitTrigger.MINIMUM_PROFIT_LOCK,
            PaperExitDecisionPolicy.decide(
                "LONG", 100.39, 99.0, 101.0,
                minimumProfitTarget = 100.40, minimumProfitArmed = true
            )
        )
        assertEquals(
            PaperExitTrigger.MINIMUM_PROFIT_LOCK,
            PaperExitDecisionPolicy.decide(
                "SHORT", 99.61, 101.0, 99.0,
                minimumProfitTarget = 99.60, minimumProfitArmed = true
            )
        )
    }

    @Test fun plannedTargetAndProtectiveStopKeepPriorityOverProfitLock() {
        assertEquals(
            PaperExitTrigger.STRUCTURAL_STOP,
            PaperExitDecisionPolicy.decide(
                "LONG", 98.9, 99.0, 101.0,
                minimumProfitTarget = 100.4, minimumProfitArmed = true
            )
        )
        assertEquals(
            PaperExitTrigger.PRICE_TARGET,
            PaperExitDecisionPolicy.decide(
                "LONG", 101.0, 99.0, 101.0,
                minimumProfitTarget = 100.4, minimumProfitArmed = true
            )
        )
    }

    @Test fun maximumHoldingTimeIsExactlyFifteenMinutesAndDoesNotOverridePriceExits() {
        val openedAt = 10_000L
        assertNull(PaperExitDecisionPolicy.decide(
            "LONG", 100.0, 99.0, 101.0,
            openedAtMs = openedAt,
            nowMs = openedAt + PaperExitDecisionPolicy.MAX_HOLDING_TIME_MS - 1L
        ))
        assertEquals(
            PaperExitTrigger.MAX_HOLD_TIME,
            PaperExitDecisionPolicy.decide(
                "LONG", 100.0, 99.0, 101.0,
                openedAtMs = openedAt,
                nowMs = openedAt + PaperExitDecisionPolicy.MAX_HOLDING_TIME_MS
            )
        )
        assertEquals(
            PaperExitTrigger.PRICE_TARGET,
            PaperExitDecisionPolicy.decide(
                "LONG", 101.0, 99.0, 101.0,
                openedAtMs = openedAt,
                nowMs = openedAt + PaperExitDecisionPolicy.MAX_HOLDING_TIME_MS
            )
        )
        assertEquals(
            PaperExitTrigger.STRUCTURAL_STOP,
            PaperExitDecisionPolicy.decide(
                "SHORT", 102.0, 101.0, 99.0,
                openedAtMs = openedAt,
                nowMs = openedAt + PaperExitDecisionPolicy.MAX_HOLDING_TIME_MS
            )
        )
    }
}
