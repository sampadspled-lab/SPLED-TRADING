package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class ManualLiveSizingPolicyTest {
    private fun input(
        side: String = "LONG",
        entry: Double = 100.0,
        stop: Double = 99.5,
        aggregateRisk: Double = 0.0,
        activeMargin: Double = 0.0,
        fx: Double = 90.0
    ) = ManualLiveSizingInput(
        accountEquityInr = 12_000.0,
        activeMarginInr = activeMargin,
        aggregateOpenRiskInr = aggregateRisk,
        usdtInr = fx,
        entryPriceUsdt = entry,
        stopPriceUsdt = stop,
        side = side
    )

    @Test fun longSizeIsBoundedBy250RupeeStopRiskAndFiveXMargin() {
        val decision = ManualLiveSizingPolicy.calculate(input())
        assertTrue(decision.rejectionReason ?: "", decision.accepted)
        val result = decision.result!!
        assertTrue(result.estimatedStopRiskInr <= 250.0 + 1e-6)
        assertTrue(result.marginRequiredInr <= 12_000.0 + 1e-6)
        assertTrue(result.notionalUsdt <= 12_000.0 * 5.0 / 90.0 + 1e-6)
        assertTrue(result.quantityBase > 0.0)
    }

    @Test fun shortStopRiskUsesAdverseUpwardExitSlippage() {
        val decision = ManualLiveSizingPolicy.calculate(
            input(side = "SHORT", entry = 100.0, stop = 100.5)
        )
        assertTrue(decision.rejectionReason ?: "", decision.accepted)
        val result = decision.result!!
        assertTrue(result.stopFillPriceUsdt > 100.5)
        assertTrue(result.estimatedStopRiskInr <= 250.0 + 1e-6)
    }

    @Test fun aggregateRiskLeavesOnlyRemainingBudgetForNextTrade() {
        val decision = ManualLiveSizingPolicy.calculate(input(aggregateRisk = 650.0))
        assertTrue(decision.rejectionReason ?: "", decision.accepted)
        val result = decision.result!!
        assertTrue(result.estimatedStopRiskInr <= 100.0 + 1e-6)
        assertTrue(result.estimatedStopRiskInr + 650.0 <= 750.0 + 1e-6)
    }

    @Test fun exhaustedAggregateRiskAndMissingFxFailClosed() {
        assertFalse(ManualLiveSizingPolicy.calculate(input(aggregateRisk = 750.0)).accepted)
        val noFx = ManualLiveSizingPolicy.calculate(input(fx = 0.0))
        assertFalse(noFx.accepted)
        assertTrue(noFx.rejectionReason!!.contains("USDT/INR"))
    }

    @Test fun wrongSideStopsAndLeverageAboveFiveAreRejected() {
        val wrongLongStop = ManualLiveSizingPolicy.calculate(input(stop = 101.0))
        assertFalse(wrongLongStop.accepted)
        assertTrue(wrongLongStop.rejectionReason!!.contains("protective direction"))

        val tooMuchLeverage = ManualLiveSizingPolicy.calculate(
            input().copy(leverage = 10.0, maxLeverage = 10.0)
        )
        assertFalse(tooMuchLeverage.accepted)
        assertTrue(tooMuchLeverage.rejectionReason!!.contains("5x"))
    }

    @Test fun openMarginIsSubtractedBeforeApplyingLeverageCap() {
        val decision = ManualLiveSizingPolicy.calculate(input(activeMargin = 4_000.0))
        assertTrue(decision.rejectionReason ?: "", decision.accepted)
        assertTrue(decision.result!!.marginRequiredInr <= 8_000.0 + 1e-6)
    }

    @Test fun manualLiveSizingUsesTheConfiguredRoundTripFeeSplitAcrossBothSides() {
        assertEquals(0.000375, ManualLiveSizingPolicy.DEFAULT_FEE_PER_SIDE_RATE, 1e-12)
        assertEquals(0.000375, input().feeRatePerSide, 1e-12)
    }
}
