package com.spledtrading.app

import kotlin.math.abs

/** Freshness and live-price drift checks for the adaptive movement scanner. */
internal object SignalFreshnessPolicy {
    const val MAX_SIGNAL_AGE_MS=5L*60L*1000L
    const val MAX_ENTRY_DRIFT_PCT=0.10
    fun maxEntryDriftPctForTimeframe(timeframeMinutes:Int,targetGrossPct:Double):Double {
        if(!targetGrossPct.isFinite()||targetGrossPct<=0.0)return MAX_ENTRY_DRIFT_PCT
        val fraction=if(timeframeMinutes==1)0.30 else 0.38
        val hardCap=if(timeframeMinutes==1)0.20 else 0.30
        return (targetGrossPct*fraction).coerceIn(MAX_ENTRY_DRIFT_PCT,hardCap)
    }
    fun isCandleClosed(closeTimeMs:Long,nowMs:Long,safetyLagMs:Long=500L)=closeTimeMs>0L&&closeTimeMs<nowMs-safetyLagMs
    fun isFresh(closeTimeMs:Long,nowMs:Long,maxAgeMs:Long=MAX_SIGNAL_AGE_MS)=closeTimeMs>0L&&closeTimeMs<=nowMs&&nowMs-closeTimeMs<=maxAgeMs
    fun maxSignalAgeMsForTimeframe(timeframeMinutes:Int):Long = if(timeframeMinutes==1) 180_000L else MAX_SIGNAL_AGE_MS
    fun isFreshForTimeframe(closeTimeMs:Long,nowMs:Long,timeframeMinutes:Int)=isFresh(closeTimeMs,nowMs,maxSignalAgeMsForTimeframe(timeframeMinutes))
    fun signalKey(symbol:String,closeTimeMs:Long):String?{
        val s=symbol.trim().uppercase();if(s.isBlank()||closeTimeMs<=0L)return null;return "$s|$closeTimeMs"
    }
    fun isEntryDriftAcceptable(referenceEntry:Double,livePrice:Double,maxDriftPct:Double=MAX_ENTRY_DRIFT_PCT):Boolean{
        if(!referenceEntry.isFinite()||!livePrice.isFinite()||referenceEntry<=0.0||livePrice<=0.0||!maxDriftPct.isFinite()||maxDriftPct<0.0)return false
        return abs(livePrice-referenceEntry)/referenceEntry*100.0<=maxDriftPct+1e-9
    }
    fun isPriceInsidePlan(side:String,livePrice:Double,stop:Double,target:Double):Boolean{
        if(!livePrice.isFinite()||!stop.isFinite()||!target.isFinite()||livePrice<=0.0||stop<=0.0||target<=0.0)return false
        return when(side){"LONG"->stop<livePrice&&livePrice<target;"SHORT"->target<livePrice&&livePrice<stop;else->false}
    }
    fun riskAmount(entry:Double,stop:Double,side:String,quantity:Double):Double?{
        if(!entry.isFinite()||!stop.isFinite()||!quantity.isFinite()||entry<=0.0||stop<=0.0||quantity<=0.0)return null
        val d=when(side){"LONG"->entry-stop;"SHORT"->stop-entry;else->return null}
        if(!d.isFinite()||d<=0.0)return null
        return (d*quantity).takeIf{it.isFinite()&&it>0.0}
    }
}
