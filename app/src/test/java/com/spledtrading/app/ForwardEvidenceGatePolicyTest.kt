package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class ForwardEvidenceGatePolicyTest {
    private fun side(trades: Int = 100, wins: Int = 65, averageNetPct: Double = 0.20) =
        SideForwardStats(
            trades = trades,
            wins = wins,
            losses = trades - wins,
            winRatePct = if (trades == 0) null else wins.toDouble() / trades * 100.0,
            averageNetPct = averageNetPct
        )

    private fun horizon(
        long: SideForwardStats = side(),
        short: SideForwardStats = side(),
        profitFactor: Double? = 1.35,
        averageNetPct: Double = 0.20
    ) = HorizonForwardStats(
        trades = long.trades + short.trades,
        wins = long.wins + short.wins,
        losses = long.losses + short.losses,
        winRatePct = 65.0,
        averageNetPct = averageNetPct,
        profitFactor = profitFactor,
        averageEstimatedTargetMinutes = 5.0,
        averageActualHoldingMinutes = 6.0,
        meanAbsoluteEtaErrorMinutes = 1.0,
        long = long,
        short = short
    )

    private fun stats(
        oneMinute: HorizonForwardStats = horizon(),
        fiveMinute: HorizonForwardStats = horizon(),
        averageNetPct: Double = 0.20,
        profitFactor: Double? = 1.35,
        drawdownPct: Double? = 3.0
    ) = ForwardValidationStats(
        trades = oneMinute.trades + fiveMinute.trades,
        wins = oneMinute.wins + fiveMinute.wins,
        losses = oneMinute.losses + fiveMinute.losses,
        breakeven = 0,
        winRatePct = 65.0,
        averageNetPct = averageNetPct,
        profitFactor = profitFactor,
        closedTradeDrawdownPct = drawdownPct,
        long = side(trades = oneMinute.long.trades + fiveMinute.long.trades,
            wins = oneMinute.long.wins + fiveMinute.long.wins),
        short = side(trades = oneMinute.short.trades + fiveMinute.short.trades,
            wins = oneMinute.short.wins + fiveMinute.short.wins),
        oneMinute = oneMinute,
        fiveMinute = fiveMinute,
        firstEntryAtMs = 1L,
        lastEntryAtMs = 2L
    )

    @Test fun passingPaperEvidenceNeeds100TradesInEachSideAndHorizon() {
        val result = ForwardEvidenceGatePolicy.evaluate(stats(), false, 250.0)
        assertTrue(result.passed)
        assertEquals(4, result.segments.size)
        assertTrue(result.segments.all { it.passed })
        assertTrue(result.segments.all { it.wilsonLowerBoundPct!! >= 50.0 })
    }

    @Test fun insufficientOrWeakOneMinuteLongSampleBlocksTheGate() {
        val weakOneMinute = horizon(long = side(trades = 99, wins = 70))
        val result = ForwardEvidenceGatePolicy.evaluate(
            stats(oneMinute = weakOneMinute), false, 250.0
        )
        assertFalse(result.passed)
        assertTrue(result.unmetReasons.any { it.contains("1m LONG") })
    }

    @Test fun highWinRateButNegativeNetExpectancyBlocksTheGate() {
        val negativeExpectation = horizon(long = side(averageNetPct = -0.01))
        val result = ForwardEvidenceGatePolicy.evaluate(
            stats(oneMinute = negativeExpectation), false, 250.0
        )
        assertFalse(result.passed)
        assertTrue(result.unmetReasons.any { it.contains("net expectancy") })
    }

    @Test fun unresolvedFundingAndExcessDrawdownBlockTheGate() {
        val fundingBlocked = ForwardEvidenceGatePolicy.evaluate(stats(), true, 250.0)
        assertFalse(fundingBlocked.passed)
        assertTrue(fundingBlocked.unmetReasons.any { it.contains("funding") })

        val drawdownBlocked = ForwardEvidenceGatePolicy.evaluate(
            stats(drawdownPct = 5.01), false, 250.0
        )
        assertFalse(drawdownBlocked.passed)
        assertTrue(drawdownBlocked.unmetReasons.any { it.contains("drawdown") })
    }

    @Test fun wilsonLowerBoundDoesNotConfuseWinRateWithConfidence() {
        val atThreshold = ForwardEvidenceGatePolicy.wilsonLowerBoundPct(60, 100)!!
        val belowThreshold = ForwardEvidenceGatePolicy.wilsonLowerBoundPct(59, 100)!!
        assertTrue(atThreshold > 50.0)
        assertTrue(belowThreshold < 50.0)
        assertNull(ForwardEvidenceGatePolicy.wilsonLowerBoundPct(2, 0))
        assertNull(ForwardEvidenceGatePolicy.wilsonLowerBoundPct(3, 2))
    }

    @Test fun aMissingProfitFactorOrNetAccountProfitNeverPasses() {
        val noProfitFactor = stats(oneMinute = horizon(profitFactor = null))
        assertFalse(ForwardEvidenceGatePolicy.evaluate(noProfitFactor, false, 250.0).passed)
        assertFalse(ForwardEvidenceGatePolicy.evaluate(stats(), false, 0.0).passed)
    }
}
