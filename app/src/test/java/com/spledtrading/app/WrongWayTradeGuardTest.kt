package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class WrongWayTradeGuardTest {
    private fun trend(up: Boolean): List<OhlcCandle> {
        var price = 100.0
        return (0 until 30).map { i ->
            val delta = if (up) {
                when { i < 24 -> if (i % 2 == 0) 0.07 else -0.045; i == 27 -> -0.025; else -> 0.09 }
            } else {
                when { i < 24 -> if (i % 2 == 0) -0.07 else 0.045; i == 27 -> 0.025; else -> -0.09 }
            }
            val open = price
            price += delta
            OhlcCandle(open, maxOf(open, price) + 0.015, minOf(open, price) - 0.015,
                price, 1_000.0 + if (i >= 27) 800.0 else 0.0)
        }
    }

    @Test fun alignedMomentumPassesForLongAndShort() {
        assertTrue(WrongWayTradeGuard.assess(trend(true), "LONG").accepted)
        assertTrue(WrongWayTradeGuard.assess(trend(false), "SHORT").accepted)
    }

    @Test fun oppositeDirectionSetupIsRejected() {
        assertFalse(WrongWayTradeGuard.assess(trend(false), "LONG").accepted)
        assertFalse(WrongWayTradeGuard.assess(trend(true), "SHORT").accepted)
    }

    @Test fun liveQuoteReversalVetoesEntry() {
        assertFalse(WrongWayTradeGuard.liveDirectionIntact("LONG", 100.0, 99.90, 99.95, 100.01))
        assertFalse(WrongWayTradeGuard.liveDirectionIntact("SHORT", 100.0, 100.10, 100.05, 99.99))
        assertTrue(WrongWayTradeGuard.liveDirectionIntact("LONG", 100.0, 100.02, 100.01, 100.03))
        assertTrue(WrongWayTradeGuard.liveDirectionIntact("SHORT", 100.0, 99.98, 99.99, 99.97))
    }

    @Test fun oppositeWickExhaustionIsRejectedForLong() {
        val candles = trend(true).toMutableList()
        val last = candles.last()
        candles[candles.lastIndex] = OhlcCandle(
            last.open, last.close + 0.40, last.low, last.close, last.volume
        )
        assertFalse(WrongWayTradeGuard.assess(candles, "LONG").accepted)
    }
}
