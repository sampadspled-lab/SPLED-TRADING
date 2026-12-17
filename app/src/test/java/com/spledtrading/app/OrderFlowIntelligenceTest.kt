package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class OrderFlowIntelligenceTest {
    private fun snapshot(time: Long = 1_000L) = OrderFlowDepthSnapshot(
        lastUpdateId = 100L,
        bids = listOf(OrderFlowLevel(99.0, 4.0), OrderFlowLevel(98.0, 6.0)),
        asks = listOf(OrderFlowLevel(101.0, 2.0), OrderFlowLevel(102.0, 3.0)),
        receivedAtMs = time
    )

    private fun bridge(time: Long = 1_100L) = OrderFlowDepthUpdate(
        firstUpdateId = 99L,
        finalUpdateId = 101L,
        previousFinalUpdateId = 98L,
        bids = listOf(OrderFlowLevel(99.0, 5.0)),
        asks = listOf(OrderFlowLevel(101.0, 2.0)),
        eventTimeMs = time
    )

    @Test fun localBookRequiresSnapshotAndSequenceBridgeBeforeMetricsAreExposed() {
        val engine = OrderFlowIntelligence()
        assertNull(engine.metrics(1_100L))
        engine.onDepthUpdate(bridge())
        assertFalse(engine.isSynchronized())
        assertTrue(engine.installSnapshot(snapshot()))
        assertTrue(engine.isSynchronized())
        assertNotNull(engine.metrics(1_200L))
    }

    @Test fun missingFirstBridgeOrPreviousUpdateGapInvalidatesBook() {
        val engine = OrderFlowIntelligence()
        assertFalse(engine.installSnapshot(snapshot()))
        assertFalse(engine.isSynchronized())
        val notBridging = bridge().copy(firstUpdateId = 102L, finalUpdateId = 103L)
        assertTrue(engine.onDepthUpdate(notBridging))
        assertTrue(engine.needsSnapshot())
        assertNull(engine.metrics(1_200L))

        val repaired = OrderFlowIntelligence()
        repaired.onDepthUpdate(bridge())
        assertTrue(repaired.installSnapshot(snapshot()))
        val gap = OrderFlowDepthUpdate(
            firstUpdateId = 108L,
            finalUpdateId = 110L,
            previousFinalUpdateId = 107L,
            bids = listOf(OrderFlowLevel(99.0, 1.0)),
            asks = emptyList(),
            eventTimeMs = 2_000L
        )
        assertTrue(repaired.onDepthUpdate(gap))
        assertTrue(repaired.needsSnapshot())
        assertNull(repaired.metrics(2_100L))
    }

    @Test fun zeroQuantityDeletesPriceLevelAndMetricsRespectBookFreshness() {
        val engine = OrderFlowIntelligence()
        engine.onDepthUpdate(bridge())
        assertTrue(engine.installSnapshot(snapshot()))
        val deleteBid = OrderFlowDepthUpdate(
            firstUpdateId = 102L,
            finalUpdateId = 102L,
            previousFinalUpdateId = 101L,
            bids = listOf(OrderFlowLevel(99.0, 0.0)),
            asks = emptyList(),
            eventTimeMs = 2_000L
        )
        assertFalse(engine.onDepthUpdate(deleteBid))
        val metrics = engine.metrics(2_100L)
        assertNotNull(metrics)
        assertTrue(metrics!!.spreadPct > 0.0)
        assertNull(engine.metrics(6_000L))
    }

    @Test fun aggressorSideAndPotentialAbsorptionAreCalculatedFromTradesAndPriceResponse() {
        val engine = OrderFlowIntelligence()
        engine.onDepthUpdate(bridge())
        assertTrue(engine.installSnapshot(snapshot()))

        // Maintain a stable midpoint ten seconds later while aggressive sellers hit bids.
        val depthRefresh = OrderFlowDepthUpdate(
            firstUpdateId = 102L,
            finalUpdateId = 102L,
            previousFinalUpdateId = 101L,
            bids = listOf(OrderFlowLevel(99.0, 5.0)),
            asks = listOf(OrderFlowLevel(101.0, 2.0)),
            eventTimeMs = 11_200L
        )
        assertFalse(engine.onDepthUpdate(depthRefresh))
        repeat(4) { index ->
            engine.onAggressorTrade(
                OrderFlowAggressorTrade(
                    price = 99.0,
                    quantity = 3.0,
                    buyerIsMaker = true,
                    eventTimeMs = 11_300L + index
                )
            )
        }
        val metrics = engine.metrics(11_500L)
        assertNotNull(metrics)
        assertTrue(metrics!!.takerBuyRatio < 0.5)
        assertTrue(metrics.signedTradePressure < -0.25)
        assertTrue(metrics.potentialBuyAbsorption)
        assertFalse(metrics.potentialSellAbsorption)
        assertEquals(4, metrics.tradeCount)
    }

    @Test fun aggressiveBuyerFlowIsNotConfusedWithBuyerMakerFlag() {
        val engine = OrderFlowIntelligence()
        engine.onDepthUpdate(bridge())
        assertTrue(engine.installSnapshot(snapshot()))
        repeat(3) { index ->
            engine.onAggressorTrade(
                OrderFlowAggressorTrade(
                    price = 101.0,
                    quantity = 2.0,
                    buyerIsMaker = false,
                    eventTimeMs = 1_200L + index
                )
            )
        }
        val metrics = engine.metrics(1_300L)
        assertNotNull(metrics)
        assertTrue(metrics!!.takerBuyRatio > 0.99)
        assertTrue(metrics.signedTradePressure > 0.99)
    }

    @Test fun invalidSnapshotAndInvalidLevelsNeverCreateTradableMetrics() {
        val engine = OrderFlowIntelligence()
        val invalid = snapshot().copy(bids = listOf(OrderFlowLevel(Double.NaN, 1.0)))
        assertFalse(engine.installSnapshot(invalid))
        assertNull(engine.metrics(2_000L))
    }

    @Test fun forceOrderBuyAndSellSidesMapToShortAndLongLiquidations() {
        val engine = OrderFlowIntelligence()
        engine.onDepthUpdate(bridge())
        assertTrue(engine.installSnapshot(snapshot()))
        // SELL force-order closes long exposure; BUY force-order closes short exposure.
        engine.onLiquidation("SELL", 99.0, 2.0, 1_200L)
        engine.onLiquidation("BUY", 101.0, 3.0, 1_300L)
        val metrics = engine.metrics(1_400L)
        assertNotNull(metrics)
        assertEquals(198.0, metrics!!.observedLongLiquidationNotional, 1e-9)
        assertEquals(303.0, metrics.observedShortLiquidationNotional, 1e-9)
        assertEquals(2, metrics.liquidationSnapshotCount)
        assertEquals((303.0 - 198.0) / (303.0 + 198.0), metrics.observedLiquidationSkew, 1e-9)
    }

    @Test fun invalidOrZeroLiquidationFillDoesNotCreateSnapshot() {
        val engine = OrderFlowIntelligence()
        engine.onDepthUpdate(bridge())
        assertTrue(engine.installSnapshot(snapshot()))
        engine.onLiquidation("BUY", 100.0, 0.0, 1_200L)
        engine.onLiquidation("UNKNOWN", 100.0, 1.0, 1_200L)
        val metrics = engine.metrics(1_400L)
        assertNotNull(metrics)
        assertEquals(0, metrics!!.liquidationSnapshotCount)
        assertEquals(0.0, metrics.observedShortLiquidationNotional, 1e-9)
    }
}
