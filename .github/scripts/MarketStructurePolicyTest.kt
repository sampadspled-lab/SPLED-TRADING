package com.spledtrading.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Synthetic regression cases for 1m liquidity sweeps and continuation gating. */
class MarketStructurePolicyTest {
    private fun flatBars(count: Int = 20): MutableList<OhlcCandle> =
        MutableList(count) { OhlcCandle(100.0, 100.3, 99.7, 100.05, 100.0) }

    @Test
    fun longFalseBreakReclaimUsesSweepLowAsStopAnchor() {
        val bars = flatBars()
        bars[16] = OhlcCandle(100.15, 100.55, 99.45, 100.35, 180.0)
        bars[17] = OhlcCandle(100.35, 100.78, 100.25, 100.68, 140.0)
        bars[18] = OhlcCandle(100.68, 101.08, 100.58, 100.98, 150.0)
        bars[19] = OhlcCandle(100.98, 101.38, 100.88, 101.28, 160.0)
        val result = MarketStructurePolicy.assess("LONG", bars, 100.0)
        assertTrue(result.eligible)
        assertTrue(result.falseBreakConfirmed)
        assertEquals(99.45, result.sweepExtreme!!, 1e-9)
        assertEquals("FALSE_BREAK_RECLAIM", result.state)
    }

    @Test
    fun shortFalseBreakReclaimUsesSweepHighAsStopAnchor() {
        val bars = flatBars()
        bars[16] = OhlcCandle(99.85, 100.55, 99.45, 99.65, 180.0)
        bars[17] = OhlcCandle(99.65, 99.75, 99.22, 99.32, 140.0)
        bars[18] = OhlcCandle(99.32, 99.42, 98.92, 99.02, 150.0)
        bars[19] = OhlcCandle(99.02, 99.12, 98.62, 98.72, 160.0)
        val result = MarketStructurePolicy.assess("SHORT", bars, 100.0)
        assertTrue(result.eligible)
        assertTrue(result.falseBreakConfirmed)
        assertEquals(100.55, result.sweepExtreme!!, 1e-9)
        assertEquals("FALSE_BREAK_RECLAIM", result.state)
    }

    @Test
    fun unconfirmedSweepIsRejectedUntilTwoClosesReclaimLevel() {
        val bars = flatBars()
        bars[17] = OhlcCandle(100.05, 100.25, 99.40, 100.02, 160.0)
        bars[18] = OhlcCandle(100.02, 100.08, 99.72, 99.92, 120.0)
        bars[19] = OhlcCandle(99.92, 100.18, 99.82, 100.08, 130.0)
        val result = MarketStructurePolicy.assess("LONG", bars, 100.0)
        assertFalse(result.eligible)
        assertFalse(result.falseBreakConfirmed)
        assertEquals("SWEEP_RECLAIM_PENDING", result.state)
    }

    @Test
    fun acceptedBreakdownRejectsLong() {
        val bars = flatBars()
        bars[18] = OhlcCandle(99.80, 99.92, 99.25, 99.45, 150.0)
        bars[19] = OhlcCandle(99.45, 99.55, 98.95, 99.10, 170.0)
        val result = MarketStructurePolicy.assess("LONG", bars, 100.0)
        assertFalse(result.eligible)
        assertEquals("BREAKDOWN_ACCEPTED", result.state)
    }

    @Test
    fun flatDojiLikeActionFailsContinuationStrength() {
        val result = MarketStructurePolicy.assess("LONG", flatBars(), 90.0)
        assertFalse(result.eligible)
        assertEquals("WEAK_CONTINUATION", result.state)
    }
}
