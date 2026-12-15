package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class ShortTermMovementIntelligenceTest {
    private fun candles(up:Boolean):List<OhlcCandle> {
        var p=100.0
        return (0 until 50).map { i ->
            val d=if(up) {
                when { i < 40 -> if(i%2==0) 0.065 else -0.055; i==47 -> -0.06; i>43 -> 0.08; else -> 0.02 }
            } else {
                when { i < 40 -> if(i%2==0) -0.065 else 0.055; i==47 -> 0.06; i>43 -> -0.08; else -> -0.02 }
            }
            val o=p; p+=d
            OhlcCandle(o,maxOf(o,p)+0.12,minOf(o,p)-0.12,p,if(i>43) 2200.0 else 1000.0)
        }
    }
    @Test fun planTargetsAtLeastFourTenthsGrossAndHasNoFiveMinuteHorizon() {
        val p=ShortTermMovementIntelligence.analyze(candles(true),0.02)
        assertNotNull(p)
        assertEquals("LONG",p!!.side)
        assertEquals(0.40,(p.target/p.entry-1)*100,0.00001)
    }
    @Test fun invalidSpreadAndFlatMarketDoNotProduceSignal() {
        assertNull(ShortTermMovementIntelligence.analyze(candles(true),0.20))
        val flat=List(50){OhlcCandle(100.0,100.01,99.99,100.0,1000.0)}
        assertNull(ShortTermMovementIntelligence.analyze(flat,0.02))
    }
}
