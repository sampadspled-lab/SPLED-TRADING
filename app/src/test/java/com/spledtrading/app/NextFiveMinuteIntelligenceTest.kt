package com.spledtrading.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class NextFiveMinuteIntelligenceTest {
    @Test
    fun wilderRsiHandlesRisingFallingAndFlatSeries() {
        val rising = (100..140).map { it.toDouble() }
        val falling = (100 downTo 60).map { it.toDouble() }
        val flat = List(41) { 100.0 }

        assertEquals(100.0, NextFiveMinuteIntelligence.wilderRsi(rising, 14).last(), 1e-9)
        assertEquals(0.0, NextFiveMinuteIntelligence.wilderRsi(falling, 14).last(), 1e-9)
        assertEquals(50.0, NextFiveMinuteIntelligence.wilderRsi(flat, 14).last(), 1e-9)
    }

    @Test
    fun longAndShortNetTargetsIncludeBothFeesAndExitSlippage() {
        val fee = NetProfitPolicy.FEE_PER_SIDE_RATE
        val slippage = NetProfitPolicy.effectiveSlippageRate(0.04)!!
        val longEntryFill = 100.05
        val shortEntryFill = 99.95

        for (target in listOf(0.40, 0.70)) {
            val longExit = NetProfitPolicy.marketPriceForNetTarget("LONG", longEntryFill, target, fee, slippage)
            val shortExit = NetProfitPolicy.marketPriceForNetTarget("SHORT", shortEntryFill, target, fee, slippage)
            assertNotNull(longExit)
            assertNotNull(shortExit)
            assertEquals(target,
                NetProfitPolicy.netReturnPct("LONG", longEntryFill, longExit!!, fee, slippage)!!, 1e-8)
            assertEquals(target,
                NetProfitPolicy.netReturnPct("SHORT", shortEntryFill, shortExit!!, fee, slippage)!!, 1e-8)
            assertTrue(longExit!! > longEntryFill)
            assertTrue(shortExit!! < shortEntryFill)
        }
    }

    @Test
    fun roundTripCostAddsFeeBaseSlippageAndObservedSpread() {
        assertEquals(0.255, NetProfitPolicy.estimatedRoundTripCostPct(0.08)!!, 1e-9)
        assertNull(NetProfitPolicy.estimatedRoundTripCostPct(0.081))
        assertNull(NetProfitPolicy.effectiveSlippageRate(Double.NaN))
    }

    @Test
    fun wideSpreadIsRejectedBeforeSignalScoring() {
        val oneMinute = List(80) { i ->
            val close = 100.0 + i * 0.03
            OhlcCandle(close - 0.01, close + 0.03, close - 0.02, close, 1000.0)
        }
        val fiveMinute = List(40) { i ->
            val close = 100.0 + i * 0.15
            OhlcCandle(close - 0.05, close + 0.10, close - 0.08, close, 5000.0)
        }
        assertNull(NextFiveMinuteIntelligence.analyze(oneMinute, fiveMinute, 0.081))
    }

    @Test
    fun flatMarketDoesNotCreateDirectionalSignal() {
        val oneMinute = List(80) {
            OhlcCandle(100.0, 100.01, 99.99, 100.0, 1000.0)
        }
        val fiveMinute = List(40) {
            OhlcCandle(100.0, 100.02, 99.98, 100.0, 5000.0)
        }
        assertNull(NextFiveMinuteIntelligence.analyze(oneMinute, fiveMinute, 0.02))
    }
}
