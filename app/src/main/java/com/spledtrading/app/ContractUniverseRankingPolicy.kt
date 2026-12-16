package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.ln1p

/** Ranking-only liquidity/activity score for the 500-contract scan universe. */
internal object ContractUniverseRankingPolicy {
    fun score(
        quoteVolume: Double,
        maxQuoteVolume: Double,
        dailyRangePct: Double,
        dailyMovePct: Double,
        spreadPct: Double?
    ): Double {
        if (!quoteVolume.isFinite() || quoteVolume <= 0.0 ||
            !maxQuoteVolume.isFinite() || maxQuoteVolume <= 0.0 ||
            !dailyRangePct.isFinite() || dailyRangePct < 0.0 ||
            !dailyMovePct.isFinite()
        ) return 0.0

        val liquidity = (ln1p(quoteVolume) / ln1p(maxQuoteVolume)).coerceIn(0.0, 1.0)
        val movementCapacity = (dailyRangePct / 12.0).coerceIn(0.0, 1.0)
        val activity = (abs(dailyMovePct) / 20.0).coerceIn(0.0, 1.0)
        val executionQuality = spreadPct
            ?.takeIf { it.isFinite() && it >= 0.0 }
            ?.let { (1.0 - it / NetProfitPolicy.MAX_SPREAD_PCT).coerceIn(0.0, 1.0) }
            ?: 0.0

        // Liquidity leads; range and activity find tradable movers; spread reduces
        // the priority of contracts that are expensive to execute.
        return (liquidity * 0.45 + movementCapacity * 0.25 +
            activity * 0.15 + executionQuality * 0.15) * 100.0
    }
}
