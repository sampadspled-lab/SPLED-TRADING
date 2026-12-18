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
        assertTrue(result.directionConfirmed)
        assertTrue(result.supportingEvidence.size >= 2)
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
        assertFalse(result.directionConfirmed)
        assertTrue(result.scoreAdjustment >= -6.0)
        assertTrue(result.summary.contains("opposed") || result.summary.contains("opposing"))
    }

    @Test fun missingAdvancedFeedsDoNotCreateFalseDirectionConfirmation() {
        val result = AdvancedMarketIntelligence.evaluate(
            side = "SHORT",
            baseTimeframeBars = emptyList(),
            fifteenMinuteBars = emptyList(),
            oneHourBars = emptyList(),
            btcBaseTimeframeBars = emptyList()
        )

        assertEquals(0.0, result.scoreAdjustment, 1e-9)
        assertFalse(result.directionConfirmed)
        assertTrue(result.directionReason.contains("need at least 2"))
        assertTrue(result.summary.contains("base setup retained"))
    }

    @Test fun relativeStrengthUsesOnlyMatchingCompletedCandleCloses() {
        val coin = candles(up = true).mapIndexed { index, candle ->
            candle.copy(closeTimeMs = (index + 1L) * 60_000L)
        }
        val staleBtc = candles(up = false).mapIndexed { index, candle ->
            candle.copy(closeTimeMs = (index + 1L) * 300_000L + 30_000L)
        }
        val withoutBenchmark = AdvancedMarketIntelligence.evaluate(
            side = "LONG",
            baseTimeframeBars = coin,
            fifteenMinuteBars = emptyList(),
            oneHourBars = emptyList(),
            btcBaseTimeframeBars = emptyList(),
            baseTimeframeMinutes = 1,
            btcBaseTimeframeMinutes = 1
        )
        val mismatchedCloseTimes = AdvancedMarketIntelligence.evaluate(
            side = "LONG",
            baseTimeframeBars = coin,
            fifteenMinuteBars = emptyList(),
            oneHourBars = emptyList(),
            btcBaseTimeframeBars = staleBtc,
            baseTimeframeMinutes = 1,
            btcBaseTimeframeMinutes = 1
        )
        assertEquals(withoutBenchmark.scoreAdjustment, mismatchedCloseTimes.scoreAdjustment, 1e-9)
        assertFalse(mismatchedCloseTimes.summary.contains("relative strength"))
    }

    @Test fun benchmarkTimeframeMismatchIsNeverUsedForRelativeStrength() {
        val result = AdvancedMarketIntelligence.evaluate(
            side = "LONG",
            baseTimeframeBars = candles(up = true),
            fifteenMinuteBars = emptyList(),
            oneHourBars = emptyList(),
            btcBaseTimeframeBars = candles(up = false),
            baseTimeframeMinutes = 1,
            btcBaseTimeframeMinutes = 5
        )
        assertFalse(result.summary.contains("relative strength"))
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

    @Test fun freshSynchronizedOrderFlowImprovesAlignedLongContext() {
        val common = AdvancedMarketIntelligence.evaluate(
            side = "LONG",
            baseTimeframeBars = candles(up = true, takerBuyRatio = 0.65),
            fifteenMinuteBars = emptyList(),
            oneHourBars = emptyList(),
            btcBaseTimeframeBars = emptyList()
        )
        val now = BinanceServerClock.nowMs()
        val withFlow = AdvancedMarketIntelligence.evaluate(
            side = "LONG",
            baseTimeframeBars = candles(up = true, takerBuyRatio = 0.65),
            fifteenMinuteBars = emptyList(),
            oneHourBars = emptyList(),
            btcBaseTimeframeBars = emptyList(),
            orderFlow = OrderFlowMetrics(
                observedAtMs = now,
                bookAgeMs = 500L,
                observedLongLiquidationNotional = 0.0,
                observedShortLiquidationNotional = 0.0,
                observedLiquidationSkew = 0.0,
                liquidationSnapshotCount = 0,
                bestBidPrice = 99.99,
                bestAskPrice = 100.01,
                midPrice = 100.0,
                spreadPct = 0.02,
                depthImbalance = 0.25,
                orderFlowImbalance = 0.55,
                takerBuyRatio = 0.78,
                signedTradePressure = 0.56,
                micropriceBiasPct = 0.01,
                potentialBuyAbsorption = false,
                potentialSellAbsorption = false,
                tradeCount = 12
            )
        )
        assertTrue(withFlow.scoreAdjustment > common.scoreAdjustment)
        assertTrue(withFlow.summary.contains("live OFI supportive"))
        assertTrue(withFlow.summary.contains("aggressive flow aligned"))
    }

    @Test fun staleOrderFlowIsNeutralRatherThanPenalizingOrRejectingSetup() {
        val withoutFlow = AdvancedMarketIntelligence.evaluate(
            side = "SHORT",
            baseTimeframeBars = candles(up = false, takerBuyRatio = 0.35),
            fifteenMinuteBars = emptyList(),
            oneHourBars = emptyList(),
            btcBaseTimeframeBars = emptyList()
        )
        val stale = AdvancedMarketIntelligence.evaluate(
            side = "SHORT",
            baseTimeframeBars = candles(up = false, takerBuyRatio = 0.35),
            fifteenMinuteBars = emptyList(),
            oneHourBars = emptyList(),
            btcBaseTimeframeBars = emptyList(),
            orderFlow = OrderFlowMetrics(
                observedAtMs = BinanceServerClock.nowMs() - 20_000L,
                bookAgeMs = 20_000L,
                observedLongLiquidationNotional = 0.0,
                observedShortLiquidationNotional = 0.0,
                observedLiquidationSkew = 0.0,
                liquidationSnapshotCount = 0,
                bestBidPrice = 99.99,
                bestAskPrice = 100.01,
                midPrice = 100.0,
                spreadPct = 0.02,
                depthImbalance = -0.30,
                orderFlowImbalance = -0.70,
                takerBuyRatio = 0.20,
                signedTradePressure = -0.60,
                micropriceBiasPct = -0.02,
                potentialBuyAbsorption = false,
                potentialSellAbsorption = true,
                tradeCount = 20
            )
        )
        assertEquals(withoutFlow.scoreAdjustment, stale.scoreAdjustment, 1e-9)
        assertFalse(stale.summary.contains("live OFI"))
    }
}

class DirectionConfirmationPolicyTest {
    @Test fun twoIndependentConfirmationsAreRequired() {
        val result = DirectionConfirmationPolicy.evaluate(mapOf(
            "15m" to true, "1h" to true, "CVD" to false
        ))
        org.junit.Assert.assertTrue(result.accepted)
        org.junit.Assert.assertEquals(2, result.supportingEvidence.size)
        org.junit.Assert.assertEquals(1, result.opposingEvidence.size)
    }

    @Test fun multipleContradictionsReject() {
        val result = DirectionConfirmationPolicy.evaluate(mapOf(
            "15m" to false, "1h" to true, "CVD" to false
        ))
        org.junit.Assert.assertFalse(result.accepted)
    }

    @Test fun bothHigherTimeframesOpposingAlwaysReject() {
        val result = DirectionConfirmationPolicy.evaluate(mapOf(
            "15m" to false, "1h" to false, "CVD" to true, "structure" to true
        ))
        org.junit.Assert.assertFalse(result.accepted)
        org.junit.Assert.assertTrue(result.rejectionReason.contains("15m and 1h"))
    }

    @Test fun oneConfirmationOrMissingEvidenceDoesNotPass() {
        org.junit.Assert.assertFalse(DirectionConfirmationPolicy.evaluate(mapOf("15m" to true)).accepted)
        org.junit.Assert.assertFalse(DirectionConfirmationPolicy.evaluate(emptyMap()).accepted)
    }
}
