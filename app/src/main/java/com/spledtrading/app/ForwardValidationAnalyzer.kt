package com.spledtrading.app

import kotlin.math.max
import kotlin.math.abs

internal data class SideForwardStats(
    val trades: Int,
    val wins: Int,
    val losses: Int,
    val winRatePct: Double?,
    val averageNetPct: Double?
)

internal data class HorizonForwardStats(
    val trades: Int,
    val wins: Int,
    val losses: Int,
    val winRatePct: Double?,
    val averageNetPct: Double?,
    val profitFactor: Double?,
    val averageEstimatedTargetMinutes: Double?,
    val averageActualHoldingMinutes: Double?,
    val meanAbsoluteEtaErrorMinutes: Double?,
    val long: SideForwardStats,
    val short: SideForwardStats
)

internal data class ForwardValidationStats(
    val trades: Int,
    val wins: Int,
    val losses: Int,
    val breakeven: Int,
    val winRatePct: Double?,
    val averageNetPct: Double?,
    val profitFactor: Double?,
    /** Closed-trade equity drawdown; open-position excursions are not included. */
    val closedTradeDrawdownPct: Double?,
    val long: SideForwardStats,
    val short: SideForwardStats,
    val oneMinute: HorizonForwardStats,
    val fiveMinute: HorizonForwardStats,
    val firstEntryAtMs: Long?,
    val lastEntryAtMs: Long?
)

/**
 * Calculates realised, cost-inclusive paper results from a version-scoped forward sample.
 * Legacy history and trades without entry-time/notional metadata are intentionally excluded.
 */
internal object StrategyEpoch {
    const val ID = "spled-2.9.19-core-market-intelligence-net-floor-lock-15m-v1"
    const val LEGACY_ID = "legacy-unversioned"
    const val LABEL = "2.9.19 CORE MARKET INTELLIGENCE · 15M EXIT"
}

internal object ForwardValidationAnalyzer {
    fun calculate(
        history: List<ClosedTrade>,
        validationStartedAtMs: Long,
        startingCapitalUsdt: Double,
        strategyEpoch: String = StrategyEpoch.ID
    ): ForwardValidationStats {
        val trades = history
            .filter {
                it.strategyEpoch == strategyEpoch &&
                    it.openedAt > 0L &&
                    it.openedAt >= validationStartedAtMs &&
                    it.notionalUsdt.isFinite() &&
                    it.notionalUsdt > 0.0 &&
                    it.pnl.isFinite()
            }
            .sortedBy { it.closedAt }

        val wins = trades.count { it.pnl > 0.0 }
        val losses = trades.count { it.pnl < 0.0 }
        val breakeven = trades.size - wins - losses
        val totalPositive = trades.filter { it.pnl > 0.0 }.sumOf { it.pnl }
        val totalNegative = trades.filter { it.pnl < 0.0 }.sumOf { -it.pnl }
        val returns = trades.map { it.pnl / it.notionalUsdt * 100.0 }
        val averageNetPct = returns.average().takeIf { returns.isNotEmpty() && it.isFinite() }
        val profitFactor = if (totalNegative > 1e-9) {
            (totalPositive / totalNegative).takeIf { it.isFinite() }
        } else {
            null
        }

        var equity = startingCapitalUsdt
        var peak = startingCapitalUsdt
        var maxDrawdown = 0.0
        if (startingCapitalUsdt.isFinite() && startingCapitalUsdt > 0.0) {
            for (trade in trades) {
                equity += trade.pnl
                peak = max(peak, equity)
                if (peak > 0.0) {
                    maxDrawdown = max(maxDrawdown, (peak - equity) / peak * 100.0)
                }
            }
        }

        fun sideStats(side: String): SideForwardStats {
            val sideTrades = trades.filter { it.side == side }
            val sideWins = sideTrades.count { it.pnl > 0.0 }
            val sideLosses = sideTrades.count { it.pnl < 0.0 }
            val sideReturns = sideTrades.map { it.pnl / it.notionalUsdt * 100.0 }
            return SideForwardStats(
                trades = sideTrades.size,
                wins = sideWins,
                losses = sideLosses,
                winRatePct = if (sideTrades.isEmpty()) null else sideWins.toDouble() / sideTrades.size * 100.0,
                averageNetPct = sideReturns.average().takeIf { sideReturns.isNotEmpty() && it.isFinite() }
            )
        }

        fun sideStatsFor(source: List<ClosedTrade>, side: String): SideForwardStats {
            val sideTrades = source.filter { it.side == side }
            val sideWins = sideTrades.count { it.pnl > 0.0 }
            val sideLosses = sideTrades.count { it.pnl < 0.0 }
            val sideReturns = sideTrades.map { it.pnl / it.notionalUsdt * 100.0 }
            return SideForwardStats(
                trades = sideTrades.size,
                wins = sideWins,
                losses = sideLosses,
                winRatePct = if (sideTrades.isEmpty()) null else sideWins.toDouble() / sideTrades.size * 100.0,
                averageNetPct = sideReturns.average().takeIf { sideReturns.isNotEmpty() && it.isFinite() }
            )
        }

        fun horizonStats(timeframeMinutes: Int): HorizonForwardStats {
            val horizonTrades = trades.filter { it.timeframeMinutes == timeframeMinutes }
            val horizonWins = horizonTrades.count { it.pnl > 0.0 }
            val horizonLosses = horizonTrades.count { it.pnl < 0.0 }
            val horizonPositive = horizonTrades.filter { it.pnl > 0.0 }.sumOf { it.pnl }
            val horizonNegative = horizonTrades.filter { it.pnl < 0.0 }.sumOf { -it.pnl }
            val horizonReturns = horizonTrades.map { it.pnl / it.notionalUsdt * 100.0 }
            val etaTrades = horizonTrades.filter {
                it.estimatedMinutesToTarget.isFinite() && it.estimatedMinutesToTarget > 0.0
            }
            val actualHoldingMinutes = horizonTrades.map {
                (it.closedAt - it.openedAt).coerceAtLeast(0L) / 60_000.0
            }
            val absoluteEtaErrors = etaTrades.map { trade ->
                abs(
                    trade.estimatedMinutesToTarget -
                        (trade.closedAt - trade.openedAt).coerceAtLeast(0L) / 60_000.0
                )
            }
            return HorizonForwardStats(
                trades = horizonTrades.size,
                wins = horizonWins,
                losses = horizonLosses,
                winRatePct = if (horizonTrades.isEmpty()) null
                    else horizonWins.toDouble() / horizonTrades.size * 100.0,
                averageNetPct = horizonReturns.average().takeIf {
                    horizonReturns.isNotEmpty() && it.isFinite()
                },
                profitFactor = if (horizonNegative > 1e-9)
                    (horizonPositive / horizonNegative).takeIf { it.isFinite() } else null,
                averageEstimatedTargetMinutes = etaTrades.map { it.estimatedMinutesToTarget }
                    .average().takeIf { etaTrades.isNotEmpty() && it.isFinite() },
                averageActualHoldingMinutes = actualHoldingMinutes.average()
                    .takeIf { actualHoldingMinutes.isNotEmpty() && it.isFinite() },
                meanAbsoluteEtaErrorMinutes = absoluteEtaErrors.average()
                    .takeIf { absoluteEtaErrors.isNotEmpty() && it.isFinite() },
                long = sideStatsFor(horizonTrades, "LONG"),
                short = sideStatsFor(horizonTrades, "SHORT")
            )
        }

        return ForwardValidationStats(
            trades = trades.size,
            wins = wins,
            losses = losses,
            breakeven = breakeven,
            winRatePct = if (trades.isEmpty()) null else wins.toDouble() / trades.size * 100.0,
            averageNetPct = averageNetPct,
            profitFactor = profitFactor,
            closedTradeDrawdownPct = if (trades.isEmpty()) null else maxDrawdown,
            long = sideStats("LONG"),
            short = sideStats("SHORT"),
            oneMinute = horizonStats(1),
            fiveMinute = horizonStats(5),
            firstEntryAtMs = trades.minOfOrNull { it.openedAt },
            lastEntryAtMs = trades.maxOfOrNull { it.openedAt }
        )
    }
}
