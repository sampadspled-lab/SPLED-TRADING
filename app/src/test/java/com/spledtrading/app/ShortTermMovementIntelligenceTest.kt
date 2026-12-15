package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class ShortTermMovementIntelligenceTest {
    private fun trend(up:Boolean):List<OhlcCandle>{
        var p=100.0
        return (0 until 70).map{i->
            val d=if(up){if(i%4==0)-0.03 else 0.065}else{if(i%4==0)0.03 else -0.065}
            val o=p;p+=d
            OhlcCandle(o,maxOf(o,p)+0.04,minOf(o,p)-0.04,p,if(i>=68)2200.0 else 1000.0)
        }
    }
    @Test fun usesThreeMinuteSourceBarsWithNoFixedForecastHorizon(){
        assertEquals("3m",ShortTermMovementIntelligence.INPUT_INTERVAL)
        val p=ShortTermMovementIntelligence.analyze(trend(true),0.02)
        assertNotNull(p);assertEquals("LONG",p!!.side)
        assertEquals(0.40,(p.target/p.entry-1.0)*100.0,1e-6)
    }
    @Test fun shortMomentumCanQualify(){
        val p=ShortTermMovementIntelligence.analyze(trend(false),0.02)
        assertNotNull(p);assertEquals("SHORT",p!!.side)
        assertEquals(0.40,(1.0-p.target/p.entry)*100.0,1e-6)
    }
    @Test fun flatMarketAndUntradeableSpreadDoNotCreateSignals(){
        assertNull(ShortTermMovementIntelligence.analyze(trend(true),0.121))
        val flat=List(50){OhlcCandle(100.0,100.01,99.99,100.0,1000.0)}
        assertNull(ShortTermMovementIntelligence.analyze(flat,0.02))
    }
}
