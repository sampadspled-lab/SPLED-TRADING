package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class FastTargetPriorityPolicyTest {
    private fun signal(
        symbol: String,
        targetPct: Double,
        capacityPct: Double,
        score: Double
    ) = Signal(
        symbol = symbol,
        side = "LONG",
        score = score,
        baseScore = score,
        entry = 100.0,
        target = 100.0 * (1.0 + targetPct / 100.0),
        stop = 99.5,
        stopPct = 0.5,
        targetGrossPct = targetPct,
        expectedGrossMovePct = capacityPct,
        reason = "test"
    )

    @Test fun fasterTargetOpportunityRanksAheadOfHigherRawScore() {
        val slowerHighScore = signal("SLOWUSDT", 0.65, 0.80, 95.0)
        val fasterLowerScore = signal("FASTUSDT", 0.40, 1.20, 72.0)

        val ranked = FastTargetPriorityPolicy.rank(listOf(slowerHighScore, fasterLowerScore))

        assertEquals("FASTUSDT", ranked.first().symbol)
        assertEquals("SLOWUSDT", ranked.last().symbol)
    }

    @Test fun technicalScoreBreaksEqualSpeedPriority() {
        val lowerScore = signal("LOWUSDT", 0.40, 0.80, 70.0)
        val higherScore = signal("HIGHUSDT", 0.50, 1.00, 84.0)

        val ranked = FastTargetPriorityPolicy.rank(listOf(lowerScore, higherScore))

        assertEquals("HIGHUSDT", ranked.first().symbol)
    }

    @Test fun invalidMovementInputsAreRankedAfterValidSignals() {
        assertNull(FastTargetPriorityPolicy.targetEffortRatio(0.0, 1.0))
        assertNull(FastTargetPriorityPolicy.targetEffortRatio(0.4, Double.NaN))

        val invalid = signal("INVALIDUSDT", 0.4, Double.NaN, 99.0)
        val valid = signal("VALIDUSDT", 0.4, 0.8, 60.0)
        assertEquals(
            listOf("VALIDUSDT", "INVALIDUSDT"),
            FastTargetPriorityPolicy.rank(listOf(invalid, valid)).map { it.symbol }
        )
    }
}
