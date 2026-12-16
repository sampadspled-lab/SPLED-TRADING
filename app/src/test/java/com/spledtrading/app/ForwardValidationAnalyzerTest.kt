package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class ForwardValidationAnalyzerTest {
    private fun trade(
        side: String,
        pnl: Double,
        openedAt: Long,
        notional: Double = 10_000.0,
        closedAt: Long = openedAt + 60_000L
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
        strategyEpoch = StrategyEpoch.ID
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
