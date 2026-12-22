package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class FreshSignalEngineTest {
    private fun bullishBars(): List<MinuteBar> {
        val bars = mutableListOf<MinuteBar>()
        for (i in 0 until 39) {
            val close = 100.0 + i * 0.06
            bars += MinuteBar(i * 60_000L, i * 60_000L + 59_999L,
                close - 0.015, close + 0.055, close - 0.055, close, 1_000.0)
        }
        val open = bars.last().close
        bars += MinuteBar(39 * 60_000L, 39 * 60_000L + 59_999L,
            open, open + 0.34, open - 0.04, open + 0.29, 1_800.0)
        return bars
    }

    @Test
    fun freshQuoteAcceptedOnlyWithinFiveSeconds() {
        assertTrue(FreshSignalEngine.isFreshQuote(1_000_000L, 997_000L))
        assertFalse(FreshSignalEngine.isFreshQuote(1_000_000L, 994_000L))
        assertFalse(FreshSignalEngine.isFreshQuote(1_000_000L, 1_002_000L))
    }

    @Test
    fun bullishBreakoutBuildsDynamicTargetAndStop*) {
        val bars = bullishBars()
        val plan = FreshSignalEngine.plan("LONG", bars.last().close, bars)
        assertNotNull("A clean 1m breakout should create a plan", plan)
        assertTrue(plan!!.targetPct > 0.50)
        assertTrue(plan.stopPct <= 1.50)
        assertTrue(plan.targetPcct <= FreshSignalEngine.MAX_TARGET_PCT)
        assertTrue(plan.targetPcct >= plan.stopPct)
        assertTrue(plan.stop < bars.last().close)
        assertTrue(plan.target > bars.last().close)
    }

    @Test
    fun livePriceDriftAboveTwentyBasisPointsRejectsOldBreakoutEntry() {
        val bars = bullishBars()
        val staleChasePrice = bars.last().close * 1.0025
        assertNull(FreshSignalEngine.plan("LONG", staleChasePrice, bars))
    }

    @Test
    fun closedOneMinuteCandleMustBeFresh() {
        val bars = bullishBars()
        val serverTime = bars.last().closeTime + 5_000L
        assertTrue(FreshSignalEngine.isFreshBars(serverTime, bars))
        assertFalse(FreshSignalEngine.isFreshBars(bars.last().closeTime + 65_001L, bars))
    }

    @Test
    fun candleThatClosesBackInsideTheBreakoutLevelIsRejected() {
        val bars = bullishBars().toMutableList()
        val last = bars.last()
        // A wick-through with a close back inside the prior swing range is a false breakout.
        bars[bars.lastIndex] = last.copy(high = last.high + 0.25, close = last.open - 0.01)
        assertNull(FreshSignalEngine.plan("LONG", last.open, bars))
    }

    @Test
    fun excessiveStructuralStopIsRejectedRatherThanClamped() {
        val bars = bullishBars().toMutableList()
        for (i in bars.lastIndex - 7 until bars.lastIndex) {
            val b = bars[i]
            bars[i] = b.copy(low = b.low - 3.0)
        }
        assertNull(FreshSignalEngine.plan("LONG", bars.last().close, bars))
    }
}