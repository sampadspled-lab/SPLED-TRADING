package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

enum class PriceSetupType {
    BREAKOUT_RETEST, TREND_CONTINUATION, SWEEP_RECLAIM,
    ABSORPTION_REVERSAL, FAILED_BREAKOUT_REVERSAL, MOMENTUM_CONTINUATION
}
internal data class PriceStructureSetup(
    val type: PriceSetupType,
    val side: String,
    val triggerPrice: Double,
    val invalidationPrice: Double,
    val objectivePrice: Double,
    val qualityScore: Double,
    val rationale: String
)

/** Distinct structural patterns from completed candles; execution validation is separate. */
internal object PriceStructureSetupEngine {
    fun detect(bars: List<OhlcCandle>,sideFilter: String?=null,orderFlow: OrderFlowMetrics?=null): List<PriceStructureSetup> {
        if(bars.size<30 || (sideFilter!=null && sideFilter !in setOf("LONG","SHORT")) || bars.takeLast(30).any { !valid(it) }) return emptyList()
        val last=bars.last()
        val prior=bars.dropLast(1).takeLast(20)
        val priorHigh=prior.maxOf { it.high }
        val priorLow=prior.minOf { it.low }
        val atr=atr(bars.takeLast(15))
        if(!atr.isFinite() || atr<=0.0) return emptyList()
        val closes=bars.map { it.close }
        val fast=ema(closes,8); val slow=ema(closes,21); val previousFast=ema(closes.dropLast(2),8)
        val range=(last.high-last.low).coerceAtLeast(1e-12)
        val body=abs(last.close-last.open)/range
        val location=(last.close-last.low)/range
        val out=mutableListOf<PriceStructureSetup>()
        fun add(type: PriceSetupType,side: String,stop: Double,target: Double,score: Double,why: String) {
            if(sideFilter!=null && side!=sideFilter) return
            val protective=if(side=="LONG") stop<last.close else stop>last.close
            val ahead=if(side=="LONG") target>last.close else target<last.close
            if(protective && ahead && stop.isFinite() && target.isFinite())
                out+=PriceStructureSetup(type,side,last.close,stop,target,score.coerceIn(0.0,100.0),why)
        }
        val previous=bars[bars.lastIndex-1]
        val oldHigh=bars.dropLast(2).takeLast(20).maxOf { it.high }
        val oldLow=bars.dropLast(2).takeLast(20).minOf { it.low }
        if(previous.close>oldHigh && last.low<=oldHigh*1.0015 && last.close>oldHigh && location>=0.55)
            add(PriceSetupType.BREAKOUT_RETEST,"LONG",min(last.low,oldHigh-atr*0.15),
                nextSwing(bars.dropLast(1),"LONG",last.close)?:fallbackObjective(last.close,"LONG",atr),82.0,"prior range high broke; retest held")
        if(previous.close<oldLow && last.high>=oldLow*0.9985 && last.close<oldLow && location<=0.45)
            add(PriceSetupType.BREAKOUT_RETEST,"SHORT",max(last.high,oldLow+atr*0.15),
                nextSwing(bars.dropLast(1),"SHORT",last.close)?:fallbackObjective(last.close,"SHORT",atr),82.0,"prior range low broke; underside retest rejected")
        if(fast>slow && fast>=previousFast && last.low<=fast*1.001 && last.close>fast && last.close>last.open)
            add(PriceSetupType.TREND_CONTINUATION,"LONG",min(last.low,slow-atr*0.10),
                nextSwing(bars.dropLast(1),"LONG",last.close)?:fallbackObjective(last.close,"LONG",atr),74.0,"uptrend pullback reclaimed fast EMA")
        if(fast<slow && fast<=previousFast && last.high>=fast*0.999 && last.close<fast && last.close<last.open)
            add(PriceSetupType.TREND_CONTINUATION,"SHORT",max(last.high,slow+atr*0.10),
                nextSwing(bars.dropLast(1),"SHORT",last.close)?:fallbackObjective(last.close,"SHORT",atr),74.0,"downtrend pullback rejected at fast EMA")
        if(last.low<priorLow && last.close>priorLow && location>=0.55)
            add(PriceSetupType.SWEEP_RECLAIM,"LONG",last.low-atr*0.08,
                nextSwing(bars.dropLast(1),"LONG",last.close)?:priorHigh,86.0,"sell-side liquidity swept and reclaimed")
        if(last.high>priorHigh && last.close<priorHigh && location<=0.45)
            add(PriceSetupType.SWEEP_RECLAIM,"SHORT",last.high+atr*0.08,
                nextSwing(bars.dropLast(1),"SHORT",last.close)?:priorLow,86.0,"buy-side liquidity swept and rejected")
        val freshFlow=orderFlow!=null && orderFlow.bookAgeMs in 0L..OrderFlowIntelligence.MAX_BOOK_AGE_MS && orderFlow.observedAtMs>0L
        if(freshFlow) {
            val f=orderFlow!!
            if(f.potentialBuyAbsorption && f.tradeCount>=3 && f.signedTradePressure<=-0.25)
                add(PriceSetupType.ABSORPTION_REVERSAL,"LONG",min(last.low,priorLow)-atr*0.08,
                    nextSwing(bars.dropLast(1),"LONG",last.close)?:fallbackObjective(last.close,"LONG",atr),78.0,"sell aggression absorbed while price held; heuristic")
            if(f.potentialSellAbsorption && f.tradeCount>=3 && f.signedTradePressure>=0.25)
                add(PriceSetupType.ABSORPTION_REVERSAL,"SHORT",max(last.high,priorHigh)+atr*0.08,
                    nextSwing(bars.dropLast(1),"SHORT",last.close)?:fallbackObjective(last.close,"SHORT",atr),78.0,"buy aggression absorbed while price failed; heuristic")
        }
        if(last.high>priorHigh && last.close<priorHigh && body>=0.30 && location<=0.40)
            add(PriceSetupType.FAILED_BREAKOUT_REVERSAL,"SHORT",last.high+atr*0.10,
                nextSwing(bars.dropLast(1),"SHORT",last.close)?:priorLow,80.0,"upside breakout failed; close returned below range high")
        if(last.low<priorLow && last.close>priorLow && body>=0.30 && location>=0.60)
            add(PriceSetupType.FAILED_BREAKOUT_REVERSAL,"LONG",last.low-atr*0.10,
                nextSwing(bars.dropLast(1),"LONG",last.close)?:priorHigh,80.0,"downside breakout failed; close reclaimed range low")
        return out.distinctBy { it.type to it.side }.sortedByDescending { it.qualityScore }
    }

    private fun fallbackObjective(entry:Double,side:String,atr:Double):Double {
        val distance=max(atr*4.0,entry*0.006)
        return if(side=="LONG") entry+distance else entry-distance
    }

    private fun nextSwing(bars: List<OhlcCandle>,side: String,entry: Double): Double? {
        if(bars.size<7) return null
        val start=max(2,bars.size-35); val end=bars.lastIndex-2
        if(end<start) return null
        val levels=mutableListOf<Double>()
        for(i in start..end) {
            val c=bars[i]
            if(side=="LONG") {
                val pivot=c.high>=bars[i-1].high && c.high>bars[i-2].high && c.high>=bars[i+1].high && c.high>bars[i+2].high
                if(pivot && c.high>entry) levels+=c.high
            } else {
                val pivot=c.low<=bars[i-1].low && c.low<bars[i-2].low && c.low<=bars[i+1].low && c.low<bars[i+2].low
                if(pivot && c.low<entry) levels+=c.low
            }
        }
        return if(side=="LONG") levels.minOrNull() else levels.maxOrNull()
    }
    private fun atr(bars: List<OhlcCandle>): Double {
        if(bars.size<2) return 0.0
        return bars.drop(1).mapIndexed { i,c -> max(c.high-c.low,max(abs(c.high-bars[i].close),abs(c.low-bars[i].close))) }.average()
    }
    private fun ema(v: List<Double>,p: Int): Double {
        val k=2.0/(p+1.0); var e=v.take(p).average()
        for(i in p until v.size) e=v[i]*k+e*(1.0-k)
        return e
    }
    private fun valid(c: OhlcCandle): Boolean =
        listOf(c.open,c.high,c.low,c.close,c.volume).all { it.isFinite() } &&
            c.open>0.0 && c.low>0.0 && c.volume>=0.0 &&
            c.high>=max(c.open,c.close) && c.low<=min(c.open,c.close)
}
