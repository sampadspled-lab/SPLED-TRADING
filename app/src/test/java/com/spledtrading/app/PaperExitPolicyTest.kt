package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class PaperExitPolicyTest {
    @Test fun longPositionStaysOpenUntilStopOrNetTargetPriceIsReached() {
        assertNull(PaperExitPolicy.closeReason("LONG", 100.5, 99.0, 101.0, 2.0))
        assertEquals(
            "Net take-profit target reached",
            PaperExitPolicy.closeReason("LONG", 101.0, 99.0, 101.0, 1.0)
        )
        assertEquals(
            "Protective structural stop · invalidation",
            PaperExitPolicy.closeReason("LONG", 99.0, 99.0, 101.0, -2.0)
        )
    }

    @Test fun shortPositionUsesTheOppositePriceDirection() {
        assertNull(PaperExitPolicy.closeReason("SHORT", 99.5, 101.0, 99.0, 2.0))
        assertEquals(
            "Net take-profit target reached",
            PaperExitPolicy.closeReason("SHORT", 99.0, 101.0, 99.0, 1.0)
        )
        assertEquals(
            "Protective structural stop · invalidation",
            PaperExitPolicy.closeReason("SHORT", 101.0, 101.0, 99.0, -2.0)
        )
    }

    @Test fun targetTouchDoesNotCloseWhenNetPnlIsNotPositive() {
        assertNull(PaperExitPolicy.closeReason("LONG", 101.0, 99.0, 101.0, 0.0))
    }

    @Test fun invalidMarketValuesFailClosed() {
        assertNull(PaperExitPolicy.closeReason("LONG", Double.NaN, 99.0, 101.0, 1.0))
        assertNull(PaperExitPolicy.closeReason("UNKNOWN", 100.0, 99.0, 101.0, 1.0))
    }
}
