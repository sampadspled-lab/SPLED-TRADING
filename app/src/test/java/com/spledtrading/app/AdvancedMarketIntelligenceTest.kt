package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class AdvancedMarketIntelligenceTest {
    private fun candles(up: Boolean, takerBuyRatio: Double? = null): List<OhlcCandle> {
        var price = 100.0
        return (0 until 100).map { index ->
            val move = if (up) {
                if (index % 5 == 0) -0.025 else 0.10
            } else {
                if (index % 5 == 0) 0.025 else -0.10
            }
            val open = price
            price += move
            val volume = 1_000.0
            OhlcCandle(
                open = open,
                high = maxOf(open, price) + 0.04,
                low = minOf(open, price) - 0.04,
                close = price,
                volume = volume,
                takerBuyVolume = takerBuyRatio?.let { volume * it }
            )
        }
    }

    @Test fun alignedHigherTimeframesFlowOiAndDepthImproveLongRanking() {
        val result = AdvancedMarketIntelligence.evaluate(
            side = "LONG",
            baseTimeframeBars = candles(up = true, takerBuyRatio = 0.72),
            fifteenMinuteBars = candles(up = true, takerBuyRatio = 0.68),
            oneHourBars = candles(up = true, takerBuyRatio = 0.65),
            btcBaseTimeframeBars = candles(up = false, takerBuyRatio = 0.30),
            openInterestChangePct = 0.55,
            orderBook = OrderBookNotional(bidNotional = 30_000.0, askNotional = 10_000.0)
        )

        assertTrue(result.scoreAdjustment > 0.0)
        assertTrue(result.summary.contains("15m aligned"))
        assertTrue(result.summary.contains("1h aligned"))
        assertTrue(result.summary.contains("taker delta"))
        assertTrue(result.summary.contains("OI +0.55%"))
        assertTrue(result.summary.contains("depth pressure supportive"))
    }

    @Test fun stronglyOpposingContextReducesRankingWithoutBecomingARejection() {
        val result = AdvancedMarketIntelligence.evaluate(
            side = "LONG",
            baseTimeframeBars = candles(up = false, takerBuyRatio = 0.25),
            fifteenMinuteBars = candles(up = false, takerBuyRatio = 0.30),
            oneHourBars = candles(up = false, takerBuyRatio = 0.32),
            btcBaseTimeframeBars = candles(up = true, takerBuyRatio = 0.70),
            openInterestChangePct = 0.60,
            orderBook = OrderBookNotional(bidNotional = 10_000.0, askNotional = 30_000.0)
        )

        assertTrue(result.scoreAdjustment < 0.0)
        assertTrue(result.scoreAdjustment >= -6.0)
        assertTrue(result.summary.contains("opposed") || result.summary.contains("opposing"))
    }

    @Test fun missingAdvancedFeedsStayNeutralAndDoNotBlockBaseSetup() {
        val result = AdvancedMarketIntelligence.evaluate(
            side = "SHORT",
            baseTimeframeBars = emptyList(),
            fifteenMinuteBars = emptyList(),
            oneHourBars = emptyList(),
            btcBaseTimeframeBars = emptyList()
        )

        assertEquals(0.0, result.scoreAdjustment, 1e-9)
        assertTrue(result.summary.contains("base 3m setup retained"))
    }

    @Test fun contextPenaltyDoesNotReplaceOriginalBaseScore() {
        val base = Signal(
            symbol = "TESTUSDT",
            side = "LONG",
            score = 64.0,
            entry = 100.0,
            target = 100.4,
            stop = 99.5,
            stopPct = 0.5,
            targetGrossPct = 0.4,
            reason = "base setup"
        )
        val contextRanked = base.copy(score = 58.0)

        assertEquals(58.0, contextRanked.score, 1e-9)
        assertEquals(64.0, contextRanked.baseScore, 1e-9)
    }

    @Test fun orderBookImbalanceIsBoundedAndRejectsInvalidDepth() {
        assertEquals(0.5, OrderBookNotional(30.0, 10.0).imbalance()!!, 1e-9)
        assertEquals(-0.5, OrderBookNotional(10.0, 30.0).imbalance()!!, 1e-9)
        assertNull(OrderBookNotional(Double.NaN, 10.0).imbalance())
        assertNull(OrderBookNotional(0.0, 0.0).imbalance())
    }
}
