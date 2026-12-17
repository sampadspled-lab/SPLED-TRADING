package com.spledtrading.app

import kotlin.math.sqrt

internal data class ForwardEvidenceSegment(
    val label: String,
    val trades: Int,
    val wins: Int,
    val winRatePct: Double?,
    val wilsonLowerBoundPct: Double?,
    val averageNetPct: Double?,
    val passed: Boolean
)

internal data class ForwardEvidenceGate(
    val passed: Boolean,
    val segments: List<ForwardEvidenceSegment>,
    val unmetReasons: List<String>
)

/**
 * Conservative forward-paper evidence floor for a strategy that may later be reviewed
 * for manual-trading use. Passing this screen is NOT live-trading approval.
 *
 * The Wilson lower bound is a screening statistic that assumes independent Bernoulli
 * outcomes. Trading outcomes are often serially correlated, so independent, chronological
 * out-of-sample replay and regime analysis remain mandatory before any live-readiness claim.
 */
internal object ForwardEvidenceGatePolicy {
    const val MIN_TRADES_PER_SIDE_AND_HORIZON = 100
    const val MIN_TOTAL_TRADES = 400
    const val MIN_WILSON_LOWER_BOUND_PCT = 50.0
    const val MIN_HORIZON_PROFIT_FACTOR = 1.10
    const val MIN_OVERALL_PROFIT_FACTOR = 1.20
    const val MAX_CLOSED_DRAWDOWN_PCT = 5.0
    private const val Z_95 = 1.96

    fun evaluate(
        stats: ForwardValidationStats,
        fundingPending: Boolean,
        strategyNetPnlUsdt: Double
    ): ForwardEvidenceGate {
        val unmet = mutableListOf<String>()

        fun segment(label: String, side: SideForwardStats): ForwardEvidenceSegment {
            val lowerBound = wilsonLowerBoundPct(side.wins, side.trades)
            val enoughTrades = side.trades >= MIN_TRADES_PER_SIDE_AND_HORIZON
            val reliableWinRate = lowerBound != null &&
                lowerBound >= MIN_WILSON_LOWER_BOUND_PCT
            val positiveExpectancy = side.averageNetPct?.let { it.isFinite() && it > 0.0 } == true
            val passed = enoughTrades && reliableWinRate && positiveExpectancy

            if (!enoughTrades) {
                unmet += "$label has ${side.trades}/$MIN_TRADES_PER_SIDE_AND_HORIZON closed trades"
            } else if (!reliableWinRate) {
                unmet += "$label 95% Wilson lower bound is below 50%"
            }
            if (!positiveExpectancy) unmet += "$label net expectancy is not positive"

            return ForwardEvidenceSegment(
                label = label,
                trades = side.trades,
                wins = side.wins,
                winRatePct = side.winRatePct,
                wilsonLowerBoundPct = lowerBound,
                averageNetPct = side.averageNetPct,
                passed = passed
            )
        }

        val segments = listOf(
            segment("1m LONG", stats.oneMinute.long),
            segment("1m SHORT", stats.oneMinute.short),
            segment("5m LONG", stats.fiveMinute.long),
            segment("5m SHORT", stats.fiveMinute.short)
        )

        if (stats.trades < MIN_TOTAL_TRADES) {
            unmet += "total sample has ${stats.trades}/$MIN_TOTAL_TRADES closed trades"
        }
        if (!horizonQualityPasses(
                stats.oneMinute.trades, stats.oneMinute.wins, stats.oneMinute.losses,
                stats.oneMinute.averageNetPct, stats.oneMinute.profitFactor
            )
        ) unmet += "1m net expectancy or profit factor does not clear the minimum"
        if (!horizonQualityPasses(
                stats.fiveMinute.trades, stats.fiveMinute.wins, stats.fiveMinute.losses,
                stats.fiveMinute.averageNetPct, stats.fiveMinute.profitFactor
            )
        ) unmet += "5m net expectancy or profit factor does not clear the minimum"

        val overallProfitFactorPasses = stats.profitFactor?.let {
            it.isFinite() && it >= MIN_OVERALL_PROFIT_FACTOR
        } ?: (stats.losses == 0 && stats.wins > 0)
        if (!overallProfitFactorPasses) {
            unmet += "overall profit factor is below $MIN_OVERALL_PROFIT_FACTOR"
        }
        if (stats.averageNetPct?.let { it.isFinite() && it > 0.0 } != true) {
            unmet += "overall net expectancy is not positive"
        }
        if (stats.closedTradeDrawdownPct?.let {
                it.isFinite() && it <= MAX_CLOSED_DRAWDOWN_PCT
            } != true
        ) {
            unmet += "closed-trade drawdown is missing or above $MAX_CLOSED_DRAWDOWN_PCT%"
        }
        if (!strategyNetPnlUsdt.isFinite() || strategyNetPnlUsdt <= 0.0) {
            unmet += "strategy-only account P&L is not positive"
        }
        if (fundingPending) unmet += "Binance funding reconciliation is pending"

        return ForwardEvidenceGate(
            passed = unmet.isEmpty() && segments.all { it.passed },
            segments = segments,
            unmetReasons = unmet.distinct()
        )
    }

    /** Two-sided 95% Wilson score interval lower bound, in percent. */
    fun wilsonLowerBoundPct(wins: Int, trials: Int): Double? {
        if (trials <= 0 || wins < 0 || wins > trials) return null
        val n = trials.toDouble()
        val p = wins / n
        val z2 = Z_95 * Z_95
        val denominator = 1.0 + z2 / n
        val centre = p + z2 / (2.0 * n)
        val margin = Z_95 * sqrt((p * (1.0 - p) / n) + (z2 / (4.0 * n * n)))
        return (((centre - margin) / denominator) * 100.0).takeIf { it.isFinite() }
    }

    private fun horizonQualityPasses(
        trades: Int,
        wins: Int,
        losses: Int,
        averageNetPct: Double?,
        profitFactor: Double?
    ): Boolean {
        if (trades < 2 || averageNetPct?.let { it.isFinite() && it > 0.0 } != true) return false
        val pfPasses = profitFactor?.let {
            it.isFinite() && it >= MIN_HORIZON_PROFIT_FACTOR
        } ?: (losses == 0 && wins > 0)
        return pfPasses
    }
}
