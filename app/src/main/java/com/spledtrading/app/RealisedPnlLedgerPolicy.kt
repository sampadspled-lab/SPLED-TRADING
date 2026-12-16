package com.spledtrading.app

internal data class RealisedPnlLedger(
    val totalRealisedUsdt: Double = 0.0,
    val currentStrategyRealisedUsdt: Double = 0.0
)

internal object RealisedPnlLedgerPolicy {
    fun addClosedTrades(
        ledger: RealisedPnlLedger,
        trades: List<ClosedTrade>,
        currentStrategyEpoch: String
    ): RealisedPnlLedger {
        val valid = trades.filter { it.pnl.isFinite() }
        return RealisedPnlLedger(
            totalRealisedUsdt = ledger.totalRealisedUsdt + valid.sumOf { it.pnl },
            currentStrategyRealisedUsdt = ledger.currentStrategyRealisedUsdt +
                valid.filter { it.strategyEpoch == currentStrategyEpoch }.sumOf { it.pnl }
        )
    }

    fun addClosedFunding(
        ledger: RealisedPnlLedger,
        totalFundingDeltaUsdt: Double,
        currentStrategyFundingDeltaUsdt: Double
    ): RealisedPnlLedger {
        if (!totalFundingDeltaUsdt.isFinite() || !currentStrategyFundingDeltaUsdt.isFinite()) {
            return ledger
        }
        return RealisedPnlLedger(
            ledger.totalRealisedUsdt + totalFundingDeltaUsdt,
            ledger.currentStrategyRealisedUsdt + currentStrategyFundingDeltaUsdt
        )
    }

    fun isValid(ledger: RealisedPnlLedger): Boolean =
        ledger.totalRealisedUsdt.isFinite() && ledger.currentStrategyRealisedUsdt.isFinite()
}
