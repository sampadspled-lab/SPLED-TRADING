package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class OpportunityRankingPolicyTest {
    @Test fun highQualityQuickOpportunityRanksAboveEquivalentSlowOpportunity() {
        val quick = OpportunityRankingPolicy.rankScore(84.0, 2.0, 0.55, 0.025, 2.0)
        val slow = OpportunityRankingPolicy.rankScore(84.0, 2.0, 0.55, 0.025, 45.0)
        assertTrue(quick > slow)
    }

    @Test fun qualityAndNetRewardRiskDominateSpeedAlone() {
        val poorFast = OpportunityRankingPolicy.rankScore(55.0, 1.10, 0.41, 0.075, 1.0)
        val strongSlower = OpportunityRankingPolicy.rankScore(90.0, 2.20, 0.60, 0.025, 20.0)
        assertTrue(strongSlower > poorFast)
    }

    @Test fun minuteEstimateRespondsToTimeframeAndMomentum() {
        val quick = OpportunityRankingPolicy.estimateTimeToTarget(0.70, 0.12, 0.36, 1)!!
        val slower = OpportunityRankingPolicy.estimateTimeToTarget(0.70, 0.12, 0.36, 5)!!
        assertTrue(quick.estimatedMinutesToTarget < slower.estimatedMinutesToTarget)
        assertTrue(quick.expectedMovePerMinutePct > slower.expectedMovePerMinutePct)
        assertTrue(quick.speedLabel.isNotBlank())
    }

    @Test fun invalidMarketInputsDoNotCreateAnEta() {
        assertNull(OpportunityRankingPolicy.estimateTimeToTarget(0.4, 0.0, 0.2, 1))
        assertNull(OpportunityRankingPolicy.estimateTimeToTarget(Double.NaN, 0.1, 0.2, 1))
        assertNull(OpportunityRankingPolicy.estimateTimeToTarget(0.4, 0.1, 0.2, 0))
    }

    @Test fun oneMinuteTriggerCanUseOrderlyFiveMinutePullbackAboveSlowEma() {
        var price = 100.0
        val bars = (0 until 60).map { index ->
            val open = price
            price += if (index == 59) -0.45 else 0.12
            OhlcCandle(open, maxOf(open, price) + 0.02, minOf(open, price) - 0.02, price, 1_000.0)
        }
        val closes = bars.map { it.close }
        val fast = emaForTest(closes, 8)
        assertTrue(closes.last() < fast)
        assertTrue(OpportunityRankingPolicy.isFiveMinuteTrendAligned(bars, "LONG"))
    }

    private fun emaForTest(values: List<Double>, period: Int): Double {
        val alpha = 2.0 / (period + 1.0)
        var result = values.take(period).average()
        for (i in period until values.size) result = values[i] * alpha + result * (1.0 - alpha)
        return result
    }

    @Test fun oneMinuteDirectionRequiresMatchingFiveMinuteTrend() {
        var price = 100.0
        val rising = (0 until 40).map {
            val open = price
            price += 0.12
            OhlcCandle(open, price + 0.03, open - 0.03, price, 1000.0)
        }
        assertTrue(OpportunityRankingPolicy.isFiveMinuteTrendAligned(rising, "LONG"))
        assertFalse(OpportunityRankingPolicy.isFiveMinuteTrendAligned(rising, "SHORT"))
        assertFalse(OpportunityRankingPolicy.isFiveMinuteTrendAligned(rising, "BUY"))
    }
}
