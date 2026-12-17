package com.spledtrading.app

/**
 * Builds an eligibility list for both directions before a complete trade plan is chosen.
 * A direction must meet its own vote threshold and wrong-way check. Strong, agreeing
 * DMI and taker-flow evidence can veto the side they jointly oppose.
 */
internal object DirectionalSidePolicy {
    private const val MIN_VOTES = 5
    private const val STRONG_ADX = 22.0
    private const val MIN_DI_GAP = 5.0
    private const val STRONG_FLOW_BUY = 0.55
    private const val STRONG_FLOW_SELL = 0.45
    private const val MIN_SCORE_EDGE = 3.0

    /** Returns every independently eligible side, ordered by directional evidence. */
    fun eligibleSides(
        longVotes: Int,
        shortVotes: Int,
        longWrongWayAccepted: Boolean,
        shortWrongWayAccepted: Boolean,
        adx: Double,
        plusDi: Double,
        minusDi: Double,
        takerBuyRatio: Double?
    ): List<String> = evaluateSides(
        longVotes, shortVotes, longWrongWayAccepted, shortWrongWayAccepted,
        adx, plusDi, minusDi, takerBuyRatio
    ).map { it.first }

    /** Legacy preference helper; the full planner validates both complete plans. */
    fun selectSide(
        longVotes: Int,
        shortVotes: Int,
        longWrongWayAccepted: Boolean,
        shortWrongWayAccepted: Boolean,
        adx: Double,
        plusDi: Double,
        minusDi: Double,
        takerBuyRatio: Double?
    ): String? {
        val candidates = evaluateSides(
            longVotes, shortVotes, longWrongWayAccepted, shortWrongWayAccepted,
            adx, plusDi, minusDi, takerBuyRatio
        )
        if (candidates.isEmpty()) return null
        if (candidates.size == 1) return candidates.first().first
        val longScore = candidates.firstOrNull { it.first == "LONG" }?.second ?: return "SHORT"
        val shortScore = candidates.firstOrNull { it.first == "SHORT" }?.second ?: return "LONG"
        val edge = longScore - shortScore
        return when {
            edge >= MIN_SCORE_EDGE -> "LONG"
            edge <= -MIN_SCORE_EDGE -> "SHORT"
            else -> null
        }
    }

    private fun evaluateSides(
        longVotes: Int,
        shortVotes: Int,
        longWrongWayAccepted: Boolean,
        shortWrongWayAccepted: Boolean,
        adx: Double,
        plusDi: Double,
        minusDi: Double,
        takerBuyRatio: Double?
    ): List<Pair<String, Double>> {
        val dmiDirection = when {
            adx.isFinite() && adx >= STRONG_ADX &&
                plusDi.isFinite() && minusDi.isFinite() &&
                plusDi - minusDi >= MIN_DI_GAP -> 1
            adx.isFinite() && adx >= STRONG_ADX &&
                plusDi.isFinite() && minusDi.isFinite() &&
                minusDi - plusDi >= MIN_DI_GAP -> -1
            else -> 0
        }
        val flowDirection = when {
            takerBuyRatio != null && takerBuyRatio.isFinite() &&
                takerBuyRatio >= STRONG_FLOW_BUY && takerBuyRatio <= 1.0 -> 1
            takerBuyRatio != null && takerBuyRatio.isFinite() &&
                takerBuyRatio <= STRONG_FLOW_SELL && takerBuyRatio >= 0.0 -> -1
            else -> 0
        }
        val longOpposed = dmiDirection == -1 && flowDirection == -1
        val shortOpposed = dmiDirection == 1 && flowDirection == 1
        val candidates = mutableListOf<Pair<String, Double>>()
        if (longVotes >= MIN_VOTES && longWrongWayAccepted && !longOpposed) {
            candidates += "LONG" to directionalScore(longVotes, 1, dmiDirection, flowDirection)
        }
        if (shortVotes >= MIN_VOTES && shortWrongWayAccepted && !shortOpposed) {
            candidates += "SHORT" to directionalScore(shortVotes, -1, dmiDirection, flowDirection)
        }
        return candidates.sortedByDescending { it.second }
    }

    private fun directionalScore(
        votes: Int,
        direction: Int,
        dmiDirection: Int,
        flowDirection: Int
    ): Double {
        val dmi = when (dmiDirection) {
            direction -> 5.0
            -direction -> -5.0
            else -> 0.0
        }
        val flow = when (flowDirection) {
            direction -> 4.0
            -direction -> -4.0
            else -> 0.0
        }
        return votes * 10.0 + dmi + flow
    }
}
