package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

internal data class ShortTermMovementPlan(
    val side:String, val score:Double, val entry:Double, val target:Double, val stop:Double,
    val stopPct:Double, val pullback:Double, val confirmation:Double,
    val rangeLow:Double, val rangeHigh:Double, val expectedGrossMovePct:Double,
    val expectedNetPct:Double, val spreadPct:Double, val reason:String
)

/**
 * Adaptive short-term momentum engine. One-minute bars are input data only;
 * the plan is event/momentum based and has no fixed five-minute forecast horizon.
 */
internal object ShortTermMovementIntelligence {
    const val MIN_GROSS_MOVE_PCT = 0.40
    private const val MIN_STOP_PCT = 0.08
    private const val MAX_STOP_PCT = 0.65

    fun analyze(candles:List<OhlcCandle>, spreadPct:Double):ShortTermMovementPlan? {
        if(candles.size < 35 || !candles.all { c ->
            c.open.isFinite() && c.high.isFinite() && c.low.isFinite() && c.close.isFinite() &&
                c.volume.isFinite() && c.open>0 && c.low>0 && c.high>=max(c.open,c.close) &&
                c.low<=min(c.open,c.close) && c.volume>=0
        }) return null
        if(!spreadPct.isFinite() || spreadPct !in 0.0..0.12) return null
        val closes=candles.map{it.close}
        val last=candles.last()
        val prev=candles.dropLast(1).takeLast(5)
        val price=last.close
        val emaFast=ema(closes.takeLast(35),8)
        val emaSlow=ema(closes.takeLast(35),21)
        val rsi=rsi(closes,7)
        val rsiPrev=rsi(closes.dropLast(3),7)
        val macd=ema(closes,8)-ema(closes,21)
        val priorMacd=ema(closes.dropLast(2),8)-ema(closes.dropLast(2),21)
        val volBase=median(candles.dropLast(1).takeLast(20).map{it.volume})
        if(volBase<=0) return null
        val rvol=last.volume/volBase
        val atr=atr(candles.takeLast(15))
        val atrPct=atr/price*100.0
        if(!atrPct.isFinite() || atrPct !in 0.025..1.5) return null
        val range5=(prev.maxOf{it.high}-prev.minOf{it.low})/price*100.0
        val barRange=(last.high-last.low).coerceAtLeast(1e-12)
        val body=abs(last.close-last.open)/barRange
        val closeStrength=(last.close-last.low)/barRange
        val bullCandle=last.close>last.open && body>=0.35 && closeStrength>=0.65
        val bearCandle=last.close<last.open && body>=0.35 && closeStrength<=0.35
        val breakUp=last.close>prev.maxOf{it.high}
        val breakDown=last.close<prev.minOf{it.low}
        val longVotes=listOf(emaFast>emaSlow, rsi in 52.0..82.0, rsi>rsiPrev,
            macd>0 && macd>=priorMacd, rvol>=1.15, bullCandle || breakUp,
            price>candles.takeLast(12).map{(it.high+it.low+it.close)/3.0}.average()).count{it}
        val shortVotes=listOf(emaFast<emaSlow, rsi in 18.0..48.0, rsi<rsiPrev,
            macd<0 && macd<=priorMacd, rvol>=1.15, bearCandle || breakDown,
            price<candles.takeLast(12).map{(it.high+it.low+it.close)/3.0}.average()).count{it}
        val side=when {
            longVotes>=5 && longVotes>=shortVotes+2 -> "LONG"
            shortVotes>=5 && shortVotes>=longVotes+2 -> "SHORT"
            else -> return null
        }
        // Conservative ATR/range capacity estimate; never call this a probability.
        val grossCapacity=max(atrPct*2.2, range5*0.90)
        if(!grossCapacity.isFinite() || grossCapacity<MIN_GROSS_MOVE_PCT) return null
        val directionGuard = WrongWayTradeGuard.assess(candles, side)
        if (!directionGuard.accepted) return null
        val votes=if(side=="LONG") longVotes else shortVotes
        val entry=price
        val target=if(side=="LONG") entry*(1+MIN_GROSS_MOVE_PCT/100.0)
            else entry*(1-MIN_GROSS_MOVE_PCT/100.0)
        val slip=NetProfitPolicy.effectiveSlippageRate(spreadPct) ?: return null
        val net=NetProfitPolicy.netReturnPct(side,entry,target,NetProfitPolicy.FEE_PER_SIDE_RATE,slip) ?: return null
        val recent=candles.takeLast(8)
        val stop=if(side=="LONG") recent.minOf{it.low}-atr*0.08 else recent.maxOf{it.high}+atr*0.08
        val stopPct=abs(entry-stop)/entry*100.0
        if(!stopPct.isFinite() || stopPct !in MIN_STOP_PCT..MAX_STOP_PCT) return null
        val score=(55.0+votes*5.5+min(8.0,max(0.0,(rvol-1.0)*3.0))).coerceIn(0.0,96.0)
        val move=entry*grossCapacity/100.0
        val pullback=if(side=="LONG") entry-atr*0.12 else entry+atr*0.12
        val confirm=if(side=="LONG") entry+atr*0.06 else entry-atr*0.06
        val reason="Adaptive short-term momentum · $votes/7 checks · RSI7 %.1f".format(rsi)+
            " · RVOL %.2fx".format(rvol)+" · ATR %.3f%%".format(atrPct)+
            " · gross move capacity %.2f%%".format(grossCapacity)+" · net at 0.4%% gross %.3f%%".format(net)+
            " · wrong-way guard passed"
        return ShortTermMovementPlan(side,score,entry,target,stop,stopPct,pullback,confirm,
            entry-move,entry+move,grossCapacity,net,spreadPct,reason)
    }

    private fun ema(v:List<Double>,p:Int):Double {
        if(v.size<p) return Double.NaN
        val k=2.0/(p+1.0); var e=v.take(p).average()
        for(i in p until v.size) e=v[i]*k+e*(1-k)
        return e
    }
    private fun rsi(v:List<Double>,p:Int):Double {
        if(v.size<=p) return 50.0
        var gain=0.0; var loss=0.0
        for(i in 1..p){val d=v[i]-v[i-1];if(d>0)gain+=d else loss-=d}
        gain/=p;loss/=p
        for(i in p+1 until v.size){val d=v[i]-v[i-1];gain=(gain*(p-1)+max(d,0.0))/p;loss=(loss*(p-1)+max(-d,0.0))/p}
        return when {loss<=1e-12 && gain<=1e-12->50.0;loss<=1e-12->100.0;gain<=1e-12->0.0;else->100-100/(1+gain/loss)}
    }
    private fun atr(v:List<OhlcCandle>):Double = v.drop(1).mapIndexed{i,c->
        val pc=v[i].close;max(c.high-c.low,max(abs(c.high-pc),abs(c.low-pc)))
    }.average()
    private fun median(v:List<Double>):Double {val a=v.filter{it.isFinite()&&it>0}.sorted();if(a.isEmpty())return 0.0;val m=a.size/2;return if(a.size%2==0)(a[m-1]+a[m])/2 else a[m]}
}
