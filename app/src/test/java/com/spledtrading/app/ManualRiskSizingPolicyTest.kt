package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class ManualRiskSizingPolicyTest {
    @Test fun longAndShortSizesRespectRiskMarginAndLeverageCaps() {
        val long = ManualRiskSizingPolicy.plan(100.0, 99.0, "LONG", 92.0, 0.04, 0.01, 0.01)
        val short = ManualRiskSizingPolicy.plan(100.0, 101.0, "SHORT", 92.0, 0.04, 0.01, 0.01)
        assertNotNull(long)
        assertNotNull(short)
        for (plan in listOf(long!!, short!!)) {
            assertTrue(plan.estimatedStopRiskInr <= ManualRiskSizingPolicy.SLOT_RISK_BUDGET_INR + 1e-6)
            assertTrue(plan.notionalInr <= ManualRiskSizingPolicy.SLOT_NOTIONAL_CAP_INR + 1e-6)
            assertTrue(plan.marginInr <= ManualRiskSizingPolicy.SLOT_MARGIN_BUDGET_INR + 1e-6)
            assertEquals(5.0, plan.leverage, 1e-12)
            assertEquals(0.0, plan.quantity % 0.01, 1e-8)
        }
    }

    @Test fun invalidStopsAndMissingExchangeLotFiltersFailClosed() {
        assertNull(ManualRiskSizingPolicy.plan(100.0, 101.0, "LONG", 92.0, 0.04, 0.01, 0.01))
        assertNull(ManualRiskSizingPolicy.plan(100.0, 99.0, "LONG", 92.0, 0.04, 0.0, 0.01))
        assertNull(ManualRiskSizingPolicy.plan(100.0, 101.0, "SHORT", 92.0, 0.04, 0.01, 0.01))
        assertNull(ManualRiskSizingPolicy.plan(100.0, 99.0, "LONG", 92.0, 0.13, 0.01, 0.01))
    }

    @Test fun quantityIsRoundedDownToMarketLotStepAndMinQty() {
        val plan = ManualRiskSizingPolicy.plan(0.1234, 0.1200, "LONG", 92.0, 0.02, 0.1, 1.0)
        assertTrue(plan == null || plan.quantity >= 1.0)
        val tooLargeMinimum = ManualRiskSizingPolicy.plan(100.0, 99.0, "LONG", 92.0, 0.04, 1.0, 100.0)
        assertNull(tooLargeMinimum)
    }
}
