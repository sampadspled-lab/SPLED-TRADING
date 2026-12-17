package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

internal data class WrongWayAssessment(
    val accepted:Boolean, val reason:String,
    val signedMomentumPct:Double=0.0, val signedEmaSlopePct:Double=0.0
)

/** Minimal counter-direction veto without demanding every recent bar to align. */
internal object WrongWayTradeGuard {
    private const val MAX_ADVERSE_BAR_MOMENTUM_PCT=0.035
    private const val CONFIRMED_EMA_REVERSAL_PCT=0.035
    const val MAX_ADVERSE_LIVE_MOVE_PCT=0.05

    fun assess(candles:List<OhlcCandle>,side:String):WrongWayAssessment {
        if(side!="LONG"&&side!="SHORT")return WrongWayAssessment(false,"invalid side")
        if(candles.size<12)return WrongWayAssessment(false,"not enough bars")
        val closes=candles.map{it.close}
        if(closes.any{!it.isFinite()||it<=0.0})return WrongWayAssessment(false,"invalid closes")
        val dir=if(side=="LONG")1.0 else -1.0
        val momentum=dir*(closes.last()/closes[closes.lastIndex-3]-1.0)*100.0
        val emaNow=ema(closes,8)
        val emaThen=ema(closes.dropLast(2),8)
        val emaSlope=dir*(emaNow/emaThen-1.0)*100.0
        val correctSide=dir*(closes.last()-emaNow)>=0.0
        val last=candles.last()
        val range=(last.high-last.low).coerceAtLeast(1e-12)
        val upper=(last.high-max(last.open,last.close))/range
        val lower=(min(last.open,last.close)-last.low)/range
        val location=(last.close-last.low)/range
        val oppositeWick=if(side=="LONG")upper>=0.78&&location<=0.22 else lower>=0.78&&location>=0.78
        val adverse=momentum < -MAX_ADVERSE_BAR_MOMENTUM_PCT
        val emaReversal=emaSlope < -CONFIRMED_EMA_REVERSAL_PCT&&!correctSide&&momentum<0.0
        val failures=mutableListOf<String>()
        if(adverse)failures+="recent momentum against $side"
        if(emaReversal)failures+="confirmed EMA reversal"
        if(oppositeWick)failures+="extreme opposite-side rejection wick"
        return WrongWayAssessment(failures.isEmpty(),
            if(failures.isEmpty())"direction check passed" else failures.joinToString(", "),momentum,emaSlope)
    }

    fun liveDirectionIntact(side:String,referencePrice:Double,livePrice:Double,markPrice:Double,entryQuotePrice:Double):Boolean {
        if(side!="LONG"&&side!="SHORT")return false
        if(listOf(referencePrice,livePrice,markPrice,entryQuotePrice).any{!it.isFinite()||it<=0.0})return false
        val adverse=if(side=="LONG")max((referencePrice-livePrice)/referencePrice*100.0,
            max((referencePrice-markPrice)/referencePrice*100.0,(referencePrice-entryQuotePrice)/referencePrice*100.0))
        else max((livePrice-referencePrice)/referencePrice*100.0,
            max((markPrice-referencePrice)/referencePrice*100.0,(entryQuotePrice-referencePrice)/referencePrice*100.0))
        return adverse<=MAX_ADVERSE_LIVE_MOVE_PCT
    }
    private fun ema(v:List<Double>,p:Int):Double {
        if(v.size<p)return Double.NaN
        val k=2.0/(p+1.0);var e=v.take(p).average()
        for(i in p until v.size)e=v[i]*k+e*(1.0-k)
        return e
    }
}
