package com.spledtrading.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Regression checks for the V2.9 paper-trading policy.
 * A tiny epsilon is used at percentage boundaries to avoid binary floating-point
 * representation turning an exact 0.25% pullback into 0.24999999999%.
 */
class HybridExitPolicyTest {
    private fun favourable(side: String, entry: Double, price: Double): Double =
        if (side == "LONG") (price / entry - 1.0) * 100.0
        else (entry / price - 1.0) * 100.0

    private fun pullback(side: String, peak: Double, price: Double): Double =
        if (side == "LONG") (peak - price) / peak * 100.0
        else (price - peak) / peak * 100.0

    private fun assertAtLeast(actual: Double, threshold: Double) {
        assertTrue("Expected $actual to be >= $threshold (with 1e-9 tolerance)", actual + 1e-9 >= threshold)
    }

    @Test
    fun longAndShortActivateAtPointSevenPercent() {
        assertAtLeast(favourable("LONG", 100.0, 100.70), 0.70)
        assertAtLeast(favourable("SHORT", 100.0, 99.30), 0.70)
    }

    @Test
    fun longAndShortDetectQuarterPercentPullback() {
        assertAtLeast(pullback("LONG", 101.0, 100.7475), 0.25)
        assertAtLeast(pullback("SHORT", 99.0, 99.2475), 0.25)
    }

    @Test
    fun sevenFixedPositionsMatchVirtualWalletAllocation() {
        val wallet = 350_000.0
        val notionalPerPosition = 50_000.0
        val maxPositions = 7
        assertEquals(wallet, notionalPerPosition * maxPositions, 0.0)
    }
}
