package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class ShortTermMovementIntelligenceTest {
    private fun trend(up: Boolean, withTakerFlow: Boolean = false): List<OhlcCandle> {
        var price = 100.0
        return (0 until 70).map { i ->
            val delta = when {
                i < 55 -> if (up) {
                    if (i % 4 == 0) -0.045 else 0.09
                } else {
                    if (i % 4 == 0) 0.045 else -0.09
                }
                i < 65 -> if (up) {
                    if (i % 3 == 0) -0.10 else 0.17
                } else {
                    if (i % 3 == 0) 0.10 else -0.17
                }
                i == 65 -> if (up) 0.15 else -0.15
                else -> if (up) 0.07 else -0.07
            }
            val wick = when {
                i < 55 -> 0.035
                i < 65 -> 0.12
                else -> 0.008
            }
            val open = price
            price += delta
            val volume = if (i >= 68) 2_200.0 else 1_000.0
            val takerBuy = if (!withTakerFlow) null else volume * if (up) 0.68 else 0.32
            OhlcCandle(
                open, maxOf(open, price) + wick, minOf(open, price) - wick,
                price, volume, takerBuy
            )
        }
    }

    @Test fun usesThreeMinuteBarsAndKeepsVolumeSeparateFromDirectionalVotes() {
        assertEquals("3m", ShortTermMovementIntelligence.INPUT_INTERVAL)
        val plan = ShortTermMovementIntelligence.analyze(trend(true), 0.02)
        assertNotNull(plan)
        assertEquals("LONG", plan!!.side)
        assertTrue(plan.reason.contains("directional votes"))
        assertTrue(plan.reason.contains("RSI7"))
        assertTrue(plan.reason.contains("ATR"))
        assertTrue(plan.reason.contains("DMI ADX"))
        assertTrue(plan.targetGrossPct >= ShortTermMovementIntelligence.MIN_GROSS_MOVE_PCT)
        assertTrue(plan.targetGrossPct <= ShortTermMovementIntelligence.MAX_GROSS_TARGET_PCT)
        assertTrue(plan.expectedNetPct >= NetProfitPolicy.MIN_ACTIONABLE_NET_TARGET_PCT)
        assertTrue(plan.targetGrossPct <= ShortTermMovementIntelligence.MAX_GROSS_TARGET_PCT)
        assertEquals(
            plan.targetGrossPct,
            (plan.target / plan.entry - 1.0) * 100.0,
            1e-6
        )
    }

    @Test fun structuralStopUsesTheLatestCompletedSignalCandleInvalidation() {
        val longBars = trend(true)
        val longPlan = ShortTermMovementIntelligence.analyze(longBars, 0.02)
        assertNotNull(longPlan)
        assertTrue(longPlan!!.stop < longBars.last().low)
        assertTrue(longPlan.stop > longBars.takeLast(4).minOf { it.low })

        val shortBars = trend(false)
        val shortPlan = ShortTermMovementIntelligence.analyze(shortBars, 0.02)
        assertNotNull(shortPlan)
        assertTrue(shortPlan!!.stop > shortBars.last().high)
        assertTrue(shortPlan.stop < shortBars.takeLast(4).maxOf { it.high })
    }

    @Test fun shortMomentumCanQualifyWithAnalysisDerivedTarget() {
        val plan = ShortTermMovementIntelligence.analyze(trend(false), 0.02)
        assertNotNull(plan)
        assertEquals("SHORT", plan!!.side)
        assertTrue(plan.targetGrossPct in ShortTermMovementIntelligence.MIN_GROSS_MOVE_PCT..ShortTermMovementIntelligence.MAX_GROSS_TARGET_PCT)
        assertTrue(plan.expectedNetPct >= NetProfitPolicy.MIN_ACTIONABLE_NET_TARGET_PCT)
        assertEquals(plan.targetGrossPct, (1.0 - plan.target / plan.entry) * 100.0, 1e-6)
    }

    @Test fun takerBuySellPressureIsReadFromKlineData() {
        val long = ShortTermMovementIntelligence.analyze(trend(true, withTakerFlow = true), 0.02)
        val short = ShortTermMovementIntelligence.analyze(trend(false, withTakerFlow = true), 0.02)
        assertNotNull(long)
        assertNotNull(short)
        assertTrue(long!!.reason.contains("taker buy 68%"))
        assertTrue(short!!.reason.contains("taker buy 32%"))
    }

    @Test fun oppositeDirectionIsSelectedOnlyWhenItIndependentlyQualifies() {
        val side = DirectionalSidePolicy.selectSide(
            5, 5, false, true, 28.0, 11.0, 26.0, 0.34
        )
        assertEquals("SHORT", side)
    }

    private fun qualifiedPlan(side: String, score: Double) = ShortTermMovementPlan(
        side = side, score = score, entry = 100.0,
        target = if (side == "LONG") 100.4 else 99.6,
        stop = if (side == "LONG") 99.7 else 100.3,
        stopPct = 0.30, targetGrossPct = 0.40,
        expectedGrossMovePct = 0.70, expectedNetPct = 0.18,
        spreadPct = 0.02, reason = "synthetic qualified plan"
    )

    @Test fun choosesOppositeSideWhenOnlyThatFullPlanSurvivesGeometryAndCosts() {
        assertEquals(
            "SHORT",
            ShortTermMovementIntelligence.selectBestQualified(listOf(qualifiedPlan("SHORT", 84.0)))?.side
        )
    }

    @Test fun refusesTwoNearlyEqualFullyQualifiedDirections() {
        assertNull(
            ShortTermMovementIntelligence.selectBestQualified(
                listOf(qualifiedPlan("LONG", 82.0), qualifiedPlan("SHORT", 80.0))
            )
        )
    }

    @Test fun flatMarketAndUntradeableSpreadDoNotCreateSignals() {
        assertNull(ShortTermMovementIntelligence.analyze(trend(true), 0.121))
        val flat = List(50) {
            OhlcCandle(100.0, 100.01, 99.99, 100.0, 1_000.0)
        }
        assertNull(ShortTermMovementIntelligence.analyze(flat, 0.02))
    }

    @Test fun wrongDirectionIsNotRescuedByHighVolatility() {
        val falling = trend(false).mapIndexed { i, candle ->
            if (i == 69) candle.copy(takerBuyVolume = candle.volume * 0.95) else candle
        }
        val plan = ShortTermMovementIntelligence.analyze(falling, 0.02)
        assertNotNull(plan)
        assertEquals("SHORT", plan!!.side)
    }
}
