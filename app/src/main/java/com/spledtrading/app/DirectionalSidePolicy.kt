package com.spledtrading.app

/**
 * Chooses between independently checked LONG and SHORT candidates.
 * A direction is eligible only when its own vote count and wrong-way check pass.
 * Strong, agreeing DMI and taker-flow evidence can veto the opposite direction.
 */
internal object DirectionalSidePolicy {
    private const val MIN_VOTES = 4
    private const val STRONG_ADX = 22.0
    private const val MIN_DI_GAP = 5.0
    private const val STRONG_FLOW_BUY = 0.55
    private const val STRONG_FLOW_SELL = 0.45
    private const val MIN_SCORE_EDGE = 3.0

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

        // Two independent confirmations agreeing against a side veto that side.
        val longOpposed = dmiDirection == -1 && flowDirection == -1
        val shortOpposed = dmiDirection == 1 && flowDirection == 1
        val longEligible = longVotes >= MIN_VOTES && longWrongWayAccepted && !longOpposed
        val shortEligible = shortVotes >= MIN_VOTES && shortWrongWayAccepted && !shortOpposed

        if (longEligible && !shortEligible) return "LONG"
        if (shortEligible && !longEligible) return "SHORT"
        if (!longEligible && !shortEligible) return null

        val longScore = directionalScore(longVotes, 1, dmiDirection, flowDirection)
        val shortScore = directionalScore(shortVotes, -1, dmiDirection, flowDirection)
        val edge = longScore - shortScore
        return when {
            edge >= MIN_SCORE_EDGE -> "LONG"
            edge <= -MIN_SCORE_EDGE -> "SHORT"
            else -> null
        }
    }

    private fun directionalScore(votes: Int, direction: Int, dmiDirection: Int, flowDirection: Int): Double {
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
