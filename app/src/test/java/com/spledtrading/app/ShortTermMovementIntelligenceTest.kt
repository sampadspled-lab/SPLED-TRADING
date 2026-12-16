package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class ShortTermMovementIntelligenceTest {
    private fun trend(up: Boolean, withTakerFlow: Boolean = false): List<OhlcCandle> {
        var price = 100.0
        return (0 until 70).map { i ->
            val delta = if (up) {
                if (i % 4 == 0) -0.03 else if (i == 69) 0.52 else 0.065
            } else {
                if (i % 4 == 0) 0.03 else if (i == 69) -0.52 else -0.065
            }
            val open = price
            price += delta
            val volume = if (i >= 68) 2_200.0 else 1_000.0
            val takerBuy = if (!withTakerFlow) null else volume * if (up) 0.68 else 0.32
            OhlcCandle(
                open, maxOf(open, price) + 0.04, minOf(open, price) - 0.04,
                price, volume, takerBuy
            )
        }
    }

    @Test fun oneMinuteUsesItsOwnVoteFloorButRequiresHigherTimeframeConfirmation() {
        assertEquals("LONG", ShortTermMovementIntelligence.selectDirection(4, 3, 1))
        assertEquals("SHORT", ShortTermMovementIntelligence.selectDirection(3, 4, 1))
        assertNull(ShortTermMovementIntelligence.selectDirection(3, 2, 1))
        assertEquals("LONG", ShortTermMovementIntelligence.selectDirection(4, 2, 5))
        assertEquals("LONG", ShortTermMovementIntelligence.selectDirection(5, 3, 5))
        assertNull(ShortTermMovementIntelligence.selectDirection(5, 4, 5))
        assertNull(ShortTermMovementIntelligence.selectDirection(6, 1, 3))
    }

    @Test fun directionalVotePolicyRejectsWeakOrSplitConfluence() {
        assertEquals("LONG", ShortTermMovementIntelligence.selectDirection(5, 3))
        assertEquals("SHORT", ShortTermMovementIntelligence.selectDirection(2, 5))
        assertEquals("LONG", ShortTermMovementIntelligence.selectDirection(4, 2))
        assertNull(ShortTermMovementIntelligence.selectDirection(4, 3))
        assertNull(ShortTermMovementIntelligence.selectDirection(5, 4))
        assertNull(ShortTermMovementIntelligence.selectDirection(8, 1))
        assertNull(ShortTermMovementIntelligence.selectDirection(-1, 6))
    }

    @Test fun fiveMinuteFourVoteCandidateNeedsAnIndependentDirectionalConfirmation() {
        assertTrue(ShortTermMovementIntelligence.hasIndependentDirectionalConfirmation(
            dmiAligned = true, takerFlowAligned = false, breakoutConfirmed = false
        ))
        assertTrue(ShortTermMovementIntelligence.hasIndependentDirectionalConfirmation(
            dmiAligned = false, takerFlowAligned = true, breakoutConfirmed = false
        ))
        assertTrue(ShortTermMovementIntelligence.hasIndependentDirectionalConfirmation(
            dmiAligned = false, takerFlowAligned = false, breakoutConfirmed = true
        ))
        assertFalse(ShortTermMovementIntelligence.hasIndependentDirectionalConfirmation(
            dmiAligned = false, takerFlowAligned = false, breakoutConfirmed = false
        ))
    }

    @Test fun usesFiveMinuteBarsAndPreservesOriginalSevenVotes() {
        assertEquals("5m", ShortTermMovementIntelligence.INPUT_INTERVAL)
        val plan = ShortTermMovementIntelligence.analyze(trend(true), 0.02)
        assertNotNull(plan)
        assertEquals("LONG", plan!!.side)
        assertTrue(plan.reason.contains("base votes"))
        assertTrue(plan.reason.contains("RSI7"))
        assertTrue(plan.reason.contains("ATR"))
        assertTrue(plan.reason.contains("DMI ADX"))
        assertTrue(plan.targetGrossPct >= ShortTermMovementIntelligence.MIN_GROSS_MOVE_PCT)
        assertTrue(plan.targetGrossPct <= ShortTermMovementIntelligence.MAX_GROSS_TARGET_PCT)
        assertTrue(plan.expectedNetPct >= NetProfitPolicy.MIN_NET_PROFIT_PCT)
        assertEquals(
            plan.targetGrossPct,
            (plan.target / plan.entry - 1.0) * 100.0,
            1e-6
        )
    }

    @Test fun shortMomentumCanQualifyWithAnalysisDerivedTarget() {
        val plan = ShortTermMovementIntelligence.analyze(trend(false), 0.02)
        assertNotNull(plan)
        assertEquals("SHORT", plan!!.side)
        assertTrue(plan.targetGrossPct in 0.40..ShortTermMovementIntelligence.MAX_GROSS_TARGET_PCT)
        assertTrue(plan.expectedNetPct >= NetProfitPolicy.MIN_NET_PROFIT_PCT)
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

    @Test fun oneMinuteSetupCarriesItsOwnTargetTimeEstimate() {
        val plan = ShortTermMovementIntelligence.analyze(trend(true), 0.02, timeframeMinutes = 1)
        assertNotNull(plan)
        assertEquals("LONG", plan!!.side)
        assertTrue(plan.expectedMovePerMinutePct > 0.0)
        assertTrue(plan.estimatedMinutesToTarget >= 1.0)
        assertTrue(plan.speedLabel.isNotBlank())
        assertTrue(plan.reason.contains("1m impulse"))
        assertTrue(plan.expectedNetPct >= NetProfitPolicy.MIN_NET_PROFIT_PCT)
    }

    @Test fun fiveMinuteContinuationCanQualifyWithoutSingleHalfPercentCandle() {
        val bars = trend(true).toMutableList()
        for (i in bars.lastIndex - 2..bars.lastIndex) {
            val previous = bars[i]
            val close = previous.open * 1.0049
            bars[i] = previous.copy(
                high = close + 0.02,
                low = previous.open - 0.01,
                close = close
            )
        }
        assertTrue(kotlin.math.abs((bars.last().close / bars.last().open - 1.0) * 100.0) < 0.50)
        var rejection: String? = null
        val plan = ShortTermMovementIntelligence.analyze(bars, 0.02, onReject = { rejection = it })
        assertNotNull("Rejected because: $rejection", plan)
        assertEquals("LONG", plan!!.side)
    }

    @Test fun planFailureExplainsTheExactFirstRejectingGate() {
        val reasons = mutableListOf<String>()
        val plan = ShortTermMovementIntelligence.analyze(
            candles = trend(true),
            spreadPct = 0.121,
            timeframeMinutes = 5,
            onReject = { reasons += it }
        )
        assertNull(plan)
        assertEquals(1, reasons.size)
        assertTrue(reasons.single().contains("spread"))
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
