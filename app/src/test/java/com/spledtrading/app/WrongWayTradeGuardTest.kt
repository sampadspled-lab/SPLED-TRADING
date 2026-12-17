package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class WrongWayTradeGuardTest {
    private fun trend(up:Boolean):List<OhlcCandle>{
        var p=100.0
        return (0 until 30).map{i->
            val d=if(up){when{i<24->if(i%2==0)0.07 else -0.045;i==27->-0.025;else->0.09}}
                else{when{i<24->if(i%2==0)-0.07 else 0.045;i==27->0.025;else->-0.09}}
            val o=p;p+=d
            OhlcCandle(o,maxOf(o,p)+0.015,minOf(o,p)-0.015,p,1000.0+if(i>=27)800.0 else 0.0)
        }
    }
    @Test fun alignedMomentumPassesForLongAndShort(){
        assertTrue(WrongWayTradeGuard.assess(trend(true),"LONG").accepted)
        assertTrue(WrongWayTradeGuard.assess(trend(false),"SHORT").accepted)
    }
    @Test fun oppositeMomentumIsRejected(){
        assertFalse(WrongWayTradeGuard.assess(trend(false),"LONG").accepted)
        assertFalse(WrongWayTradeGuard.assess(trend(true),"SHORT").accepted)
    }
    @Test fun liveQuoteReversalVetoesEntry(){
        assertFalse(WrongWayTradeGuard.liveDirectionIntact("LONG",100.0,99.79,99.95,100.01))
        assertFalse(WrongWayTradeGuard.liveDirectionIntact("SHORT",100.0,100.21,100.05,99.99))
        assertTrue(WrongWayTradeGuard.liveDirectionIntact("LONG",100.0,100.02,100.01,100.03))
        assertTrue(WrongWayTradeGuard.liveDirectionIntact("SHORT",100.0,99.98,99.99,99.97))
    }
    @Test fun extremeOppositeWickIsRejected(){
        val bars=trend(true).toMutableList();val last=bars.last()
        bars[bars.lastIndex]=OhlcCandle(last.open,last.close+0.40,last.low,last.close,last.volume)
        assertFalse(WrongWayTradeGuard.assess(bars,"LONG").accepted)
    }
}
