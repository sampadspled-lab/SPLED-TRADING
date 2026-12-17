package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class NetProfitPolicyTest {
    @Test fun minimumNetTargetIsFourTenthsAndStretchTargetIsSevenTenths() {
        assertEquals(0.40, NetProfitPolicy.MIN_NET_PROFIT_PCT, 1e-9)
        assertEquals(0.40, NetProfitPolicy.ABSOLUTE_MIN_NET_PROFIT_PCT, 1e-9)
        assertEquals(NetProfitPolicy.MIN_NET_PROFIT_PCT,
            NetProfitPolicy.ABSOLUTE_MIN_NET_PROFIT_PCT, 1e-12)
        assertEquals(0.70, NetProfitPolicy.STRETCH_NET_PROFIT_PCT, 1e-9)
    }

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
    @Test fun roundTripCostIncludesFeeBaseSlippageAndObservedSpread() {
        assertEquals(0.255,NetProfitPolicy.estimatedRoundTripCostPct(0.08)!!,1e-9)
        assertNull(NetProfitPolicy.estimatedRoundTripCostPct(0.12))
        assertNull(NetProfitPolicy.estimatedRoundTripCostPct(0.081))
        assertNull(NetProfitPolicy.effectiveSlippageRate(0.081))
        assertNull(NetProfitPolicy.effectiveSlippageRate(Double.NaN))
        assertEquals(0.075,NetProfitPolicy.ROUND_TRIP_FEE_PCT,1e-12)
        assertEquals(0.000375,NetProfitPolicy.FEE_PER_SIDE_RATE,1e-12)
    }
}
