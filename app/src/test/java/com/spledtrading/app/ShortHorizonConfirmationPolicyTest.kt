package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class ShortHorizonConfirmationPolicyTest {
    private fun trend(up: Boolean, step: Double = 0.04): List<OhlcCandle> {
        var price = 100.0
        return (0 until 8).map { index ->
            val delta = if (up) step else -step
            val open = price
            price += delta
            OhlcCandle(
                open = open,
                high = maxOf(open, price) + 0.01,
                low = minOf(open, price) - 0.01,
                close = price,
                volume = 1_000.0
            )
        }
    }

    @Test fun alignedOneMinuteContinuationConfirmsBothSides() {
        val long = ShortHorizonConfirmationPolicy.assess("LONG", trend(true))
        val short = ShortHorizonConfirmationPolicy.assess("SHORT", trend(false))
        assertTrue(long.reason, long.accepted)
        assertTrue(short.reason, short.accepted)
    }

    @Test fun oppositeOneMinuteMovementDoesNotConfirmThreeMinuteSignal() {
        assertFalse(ShortHorizonConfirmationPolicy.assess("LONG", trend(false)).accepted)
        assertFalse(ShortHorizonConfirmationPolicy.assess("SHORT", trend(true)).accepted)
    }

    @Test fun fewerThanSixClosedBarsFailClosed() {
        assertFalse(ShortHorizonConfirmationPolicy.assess("LONG", trend(true).take(5)).accepted)
    }

    @Test fun extendedOneMinuteImpulseIsRejectedRatherThanChased() {
        val bars = trend(true, 0.02).toMutableList()
        val previous = bars.last()
        val open = previous.close
        bars[bars.lastIndex] = OhlcCandle(
            open = open,
            high = open + 1.2,
            low = open - 0.02,
            close = open + 1.0,
            volume = 5_000.0
        )
        val result = ShortHorizonConfirmationPolicy.assess("LONG", bars)
        assertFalse(result.accepted)
        assertTrue(result.reason.contains("extended") || result.reason.contains("momentum"))
    }

    @Test fun conservativeTargetEtaUsesOnlyAlignedDirectionalMomentum() {
        val fast = ShortHorizonConfirmationPolicy.estimateMinutesToTarget(0.40, 0.50)
        val slow = ShortHorizonConfirmationPolicy.estimateMinutesToTarget(0.40, 0.10)
        assertNotNull(fast)
        assertEquals(5.7142857, fast!!, 1e-5)
        assertNotNull(slow)
        assertTrue(slow!! > ShortHorizonConfirmationPolicy.MAX_ESTIMATED_TARGET_MINUTES)
        assertNull(ShortHorizonConfirmationPolicy.estimateMinutesToTarget(0.40, -0.10))
        assertNull(ShortHorizonConfirmationPolicy.estimateMinutesToTarget(0.0, 0.50))
        assertNull(ShortHorizonConfirmationPolicy.estimateMinutesToTarget(Double.NaN, 0.50))
    }

    @Test fun malformedBarsAndUnknownSideFailClosed() {
        assertFalse(ShortHorizonConfirmationPolicy.assess("BUY", trend(true)).accepted)
        val malformed = trend(true).toMutableList()
        malformed[3] = malformed[3].copy(high = Double.NaN)
        assertFalse(ShortHorizonConfirmationPolicy.assess("LONG", malformed).accepted)
    }
}
