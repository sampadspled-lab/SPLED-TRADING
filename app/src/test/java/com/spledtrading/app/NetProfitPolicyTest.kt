package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class NetProfitPolicyTest {
    @Test fun longAndShortNetTargetsIncludeBothFeesAndExitSlippage() {
        val fee=NetProfitPolicy.FEE_PER_SIDE_RATE
        val slip=NetProfitPolicy.effectiveSlippageRate(0.04)!!
        val longEntry=100.05
        val shortEntry=99.95
        for(target in listOf(0.40,0.70)) {
            val longExit=NetProfitPolicy.marketPriceForNetTarget("LONG",longEntry,target,fee,slip)
            val shortExit=NetProfitPolicy.marketPriceForNetTarget("SHORT",shortEntry,target,fee,slip)
            assertNotNull(longExit); assertNotNull(shortExit)
            assertEquals(target,NetProfitPolicy.netReturnPct("LONG",longEntry,longExit!!,fee,slip)!!,1e-8)
            assertEquals(target,NetProfitPolicy.netReturnPct("SHORT",shortEntry,shortExit!!,fee,slip)!!,1e-8)
            assertTrue(longExit!!>longEntry); assertTrue(shortExit!!<shortEntry)
        }
    }
    @Test fun grossMoveFloorExactlyCoversTheRequestedNetReturnOnBothSides() {
        val fee = NetProfitPolicy.FEE_PER_SIDE_RATE
        val slip = NetProfitPolicy.effectiveSlippageRate(0.04)!!
        for (side in listOf("LONG", "SHORT")) {
            val entry = 100.0
            val requiredGross = NetProfitPolicy.grossMovePctForNetTarget(
                side, entry, NetProfitPolicy.MIN_ACTIONABLE_NET_TARGET_PCT, fee, slip
            )
            assertNotNull(requiredGross)
            val exit = if (side == "LONG") entry * (1.0 + requiredGross!! / 100.0)
                else entry * (1.0 - requiredGross!! / 100.0)
            assertEquals(
                NetProfitPolicy.MIN_ACTIONABLE_NET_TARGET_PCT,
                NetProfitPolicy.netReturnPct(side, entry, exit, fee, slip)!!,
                1e-8
            )
        }
    }

    @Test fun grossMoveForNetTargetRejectsInvalidInputs() {
        assertNull(NetProfitPolicy.grossMovePctForNetTarget("LONG", 0.0, 0.15))
        assertNull(NetProfitPolicy.grossMovePctForNetTarget("UNKNOWN", 100.0, 0.15))
    }

    @Test fun roundTripCostIncludesFeeBaseSlippageAndObservedSpread() {
        assertEquals(0.255,NetProfitPolicy.estimatedRoundTripCostPct(0.08)!!,1e-9)
        assertEquals(0.295,NetProfitPolicy.estimatedRoundTripCostPct(0.12)!!,1e-9)
        assertNull(NetProfitPolicy.estimatedRoundTripCostPct(0.121))
        assertNull(NetProfitPolicy.effectiveSlippageRate(Double.NaN))
        assertEquals(0.075,NetProfitPolicy.ROUND_TRIP_FEE_PCT,1e-12)
    }
}
