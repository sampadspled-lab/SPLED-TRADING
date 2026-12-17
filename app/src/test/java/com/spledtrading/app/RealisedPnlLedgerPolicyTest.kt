package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class RealisedPnlLedgerPolicyTest {
    private fun trade(pnl: Double, epoch: String = StrategyEpoch.ID) = ClosedTrade(
        symbol = "TESTUSDT",
        side = "LONG",
        entry = 100.0,
        exit = 100.0,
        pnl = pnl,
        reason = "test",
        closedAt = 2_000L,
        openedAt = 1_000L,
        notionalUsdt = 10_000.0,
        strategyEpoch = epoch
    )

    @Test fun cumulativeRealisedTotalsDoNotDependOnRetainedHistoryWindow() {
        val firstBatch = (1..300).map { trade(1.0) }
        val ledger = RealisedPnlLedgerPolicy.addClosedTrades(
            RealisedPnlLedger(),
            firstBatch,
            StrategyEpoch.ID
        )
        val secondBatch = (1..300).map { trade(-0.25) }
        val updated = RealisedPnlLedgerPolicy.addClosedTrades(
            ledger,
            secondBatch,
            StrategyEpoch.ID
        )
        assertEquals(225.0, updated.totalRealisedUsdt, 1e-9)
        assertEquals(225.0, updated.currentStrategyRealisedUsdt, 1e-9)
    }

    @Test fun legacyTradesAffectWalletButNotCurrentStrategyEvidencePnl() {
        val updated = RealisedPnlLedgerPolicy.addClosedTrades(
            RealisedPnlLedger(),
            listOf(trade(100.0, StrategyEpoch.LEGACY_ID), trade(-20.0, StrategyEpoch.ID)),
            StrategyEpoch.ID
        )
        assertEquals(80.0, updated.totalRealisedUsdt, 1e-9)
        assertEquals(-20.0, updated.currentStrategyRealisedUsdt, 1e-9)
    }

    @Test fun lateFundingReconciliationAdjustsBothLifetimeBalancesOncePerDelta() {
        val initial = RealisedPnlLedger(250.0, 40.0)
        val updated = RealisedPnlLedgerPolicy.addClosedFunding(initial, -2.5, -1.0)
        assertEquals(247.5, updated.totalRealisedUsdt, 1e-9)
        assertEquals(39.0, updated.currentStrategyRealisedUsdt, 1e-9)
    }

    @Test fun nonFiniteFundingDeltaCannotCorruptCumulativeAccountTotals() {
        val initial = RealisedPnlLedger(250.0, 40.0)
        val updated = RealisedPnlLedgerPolicy.addClosedFunding(initial, Double.NaN, 0.0)
        assertEquals(initial, updated)
        assertTrue(RealisedPnlLedgerPolicy.isValid(updated))
    }
}
