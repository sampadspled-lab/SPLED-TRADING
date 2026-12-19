package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class ManualLiveSizingPolicyTest {
    private fun input(side:String="LONG",entry:Double=100.0,stop:Double=99.5,
                      activeMargin:Double=0.0,openRisk:Double=0.0,fx:Double=90.0)=
        ManualLiveSizingInput(12_000.0,activeMargin,openRisk,fx,entry,stop,side)

    @Test fun sizingUsesAvailableMarginWithoutFixedRupeeStopCap() {
        val d=ManualLiveSizingPolicy.calculate(input())
        assertTrue(d.rejectionReason?:"",d.accepted)
        val r=d.result!!
        assertTrue(r.marginRequiredInr<=12_000.0+1e-6)
        assertTrue(r.notionalUsdt<=12_000.0*5.0/90.0+1e-6)
        assertTrue(r.quantityBase>0.0)
        assertTrue(r.estimatedStopRiskInr>250.0)
    }
    @Test fun shortStopRiskUsesAdverseUpwardExitSlippage() {
        val d=ManualLiveSizingPolicy.calculate(input(side="SHORT",entry=100.0,stop=100.5))
        assertTrue(d.rejectionReason?:"",d.accepted)
        assertTrue(d.result!!.stopFillPriceUsdt>100.5)
    }
    @Test fun aggregateOpenRiskIsInformationalOnly() {
        assertTrue(ManualLiveSizingPolicy.calculate(input(openRisk=10_000.0)).accepted)
    }
    @Test fun missingFxWrongSideStopAndLeverageAboveFiveAreRejected() {
        assertFalse(ManualLiveSizingPolicy.calculate(input(fx=0.0)).accepted)
        assertFalse(ManualLiveSizingPolicy.calculate(input(stop=101.0)).accepted)
        assertFalse(ManualLiveSizingPolicy.calculate(input().copy(leverage=10.0,maxLeverage=10.0)).accepted)
    }
    @Test fun activeMarginIsSubtractedBeforeApplyingLeverage() {
        val d=ManualLiveSizingPolicy.calculate(input(activeMargin=4_000.0))
        assertTrue(d.rejectionReason?:"",d.accepted)
        assertTrue(d.result!!.marginRequiredInr<=8_000.0+1e-6)
    }
    @Test fun feeAssumptionIs0375PercentPerSide() {
        assertEquals(0.000375,ManualLiveSizingPolicy.DEFAULT_FEE_PER_SIDE_RATE,1e-12)
        assertEquals(0.000375,input().feeRatePerSide,1e-12)
    }
}
