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
}
