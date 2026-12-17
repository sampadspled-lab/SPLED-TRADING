package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class ForwardValidationAnalyzerTest {
    private fun trade(
        side: String,
        pnl: Double,
        openedAt: Long,
        notional: Double = 10_000.0,
        closedAt: Long = openedAt + 60_000L,
        timeframeMinutes: Int = 5,
        estimatedMinutesToTarget: Double = 0.0
    ) = ClosedTrade(
        symbol = "TESTUSDT",
        side = side,
        entry = 100.0,
        exit = 100.0,
        pnl = pnl,
        reason = "test",
        closedAt = closedAt,
        openedAt = openedAt,
        notionalUsdt = notional,
        strategyEpoch = StrategyEpoch.ID,
        timeframeMinutes = timeframeMinutes,
        estimatedMinutesToTarget = estimatedMinutesToTarget
    )

    @Test fun calculatesNetExpectancyWinRateProfitFactorAndSideBreakdown() {
        val stats = ForwardValidationAnalyzer.calculate(
            history = listOf(
                trade("LONG", 100.0, 1_000L),
                trade("SHORT", -50.0, 2_000L),
                trade("LONG", 25.0, 3_000L)
            ),
            validationStartedAtMs = 1_000L,
            startingCapitalUsdt = 350_000.0
        )

        assertEquals(3, stats.trades)
        assertEquals(2, stats.wins)
        assertEquals(1, stats.losses)
        assertEquals(66.6666667, stats.winRatePct!!, 1e-5)
        assertEquals(0.25, stats.averageNetPct!!, 1e-9)
        assertEquals(2.5, stats.profitFactor!!, 1e-9)
        assertEquals(2, stats.long.trades)
        assertEquals(1, stats.short.trades)
        assertEquals(100.0, stats.long.winRatePct!!, 1e-9)
        assertEquals(0.0, stats.short.winRatePct!!, 1e-9)
    }

    @Test fun excludesLegacyTradesAndAnythingBeforeTheValidationEpoch() {
        val stats = ForwardValidationAnalyzer.calculate(
            history = listOf(
                ClosedTrade("OLDUSDT", "LONG", 1.0, 1.1, 999.0, "legacy", 9_000L),
                trade("SHORT", 20.0, 999L),
                trade("LONG", 10.0, 1_000L),
                trade("LONG", 10.0, 1_100L, notional = Double.NaN)
            ),
            validationStartedAtMs = 1_000L,
            startingCapitalUsdt = 350_000.0
        )

        assertEquals(1, stats.trades)
        assertEquals(1, stats.wins)
        assertEquals(100.0, stats.winRatePct!!, 1e-9)
    }

    @Test fun drawdownUsesChronologicalClosedNetResults() {
        val stats = ForwardValidationAnalyzer.calculate(
            history = listOf(
                trade("LONG", 100.0, 1_000L, closedAt = 2_000L),
                trade("SHORT", -300.0, 3_000L, closedAt = 4_000L),
                trade("LONG", 200.0, 5_000L, closedAt = 6_000L)
            ),
            validationStartedAtMs = 1_000L,
            startingCapitalUsdt = 10_000.0
        )

        assertEquals((300.0 / 10_100.0) * 100.0, stats.closedTradeDrawdownPct!!, 1e-9)
    }

    @Test fun legacyAndOtherStrategyEpochTradesAreExcluded() {
        val legacy = trade("LONG", 500.0, 2_000L).copy(strategyEpoch = StrategyEpoch.LEGACY_ID)
        val other = trade("SHORT", 400.0, 3_000L).copy(strategyEpoch = "older-strategy")
        val current = trade("LONG", 100.0, 4_000L)
        val stats = ForwardValidationAnalyzer.calculate(
            history = listOf(legacy, other, current),
            validationStartedAtMs = 1_000L,
            startingCapitalUsdt = 350_000.0
        )
        assertEquals(1, stats.trades)
        assertEquals(100.0, stats.winRatePct!!, 1e-9)
    }

    @Test fun reportsSeparateOneAndFiveMinuteNetResultsAndEtaCalibration() {
        val stats = ForwardValidationAnalyzer.calculate(
            history = listOf(
                trade("LONG", 100.0, 1_000L, closedAt = 181_000L, timeframeMinutes = 1, estimatedMinutesToTarget = 2.0),
                trade("SHORT", -50.0, 200_000L, closedAt = 560_000L, timeframeMinutes = 1, estimatedMinutesToTarget = 4.0),
                trade("LONG", 25.0, 600_000L, closedAt = 2_400_000L, timeframeMinutes = 5, estimatedMinutesToTarget = 10.0),
                trade("SHORT", -25.0, 2_500_000L, closedAt = 2_800_000L, timeframeMinutes = 5, estimatedMinutesToTarget = 20.0)
            ),
            validationStartedAtMs = 1_000L,
            startingCapitalUsdt = 350_000.0
        )

        assertEquals(2, stats.oneMinute.trades)
        assertEquals(50.0, stats.oneMinute.winRatePct!!, 1e-9)
        assertEquals(0.25, stats.oneMinute.averageNetPct!!, 1e-9)
        assertEquals(2.0, stats.oneMinute.profitFactor!!, 1e-9)
        assertEquals(3.0, stats.oneMinute.averageEstimatedTargetMinutes!!, 1e-9)
        assertEquals(4.5, stats.oneMinute.averageActualHoldingMinutes!!, 1e-9)
        assertEquals(1.5, stats.oneMinute.meanAbsoluteEtaErrorMinutes!!, 1e-9)

        assertEquals(2, stats.fiveMinute.trades)
        assertEquals(0.0, stats.fiveMinute.averageNetPct!!, 1e-9)
        assertEquals(1.0, stats.fiveMinute.profitFactor!!, 1e-9)
        assertEquals(15.0, stats.fiveMinute.averageEstimatedTargetMinutes!!, 1e-9)
        assertEquals(17.5, stats.fiveMinute.averageActualHoldingMinutes!!, 1e-9)
        assertEquals(17.5, stats.fiveMinute.meanAbsoluteEtaErrorMinutes!!, 1e-9)
    }

    @Test fun noSampleNeverManufacturesZeroWinRateOrProfitFactor() {
        val stats = ForwardValidationAnalyzer.calculate(emptyList(), 1_000L, 350_000.0)

        assertEquals(0, stats.trades)
        assertNull(stats.winRatePct)
        assertNull(stats.averageNetPct)
        assertNull(stats.profitFactor)
        assertNull(stats.closedTradeDrawdownPct)
        assertNull(stats.firstEntryAtMs)
        assertNull(stats.long.winRatePct)
    }
}
