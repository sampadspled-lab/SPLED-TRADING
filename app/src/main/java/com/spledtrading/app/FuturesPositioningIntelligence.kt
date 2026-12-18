package com.spledtrading.app

internal data class FuturesPositioningSnapshot(
    val symbol:String,val observedAtMs:Long,val openInterestChangePct:Double?=null,
    val globalLongShortAccountRatio:Double?=null,val takerBuySellRatio:Double?=null,
    val fundingRatePct:Double?=null,val markIndexPremiumPct:Double?=null
)
internal data class PositioningAssessment(
    val scoreAdjustment:Double,val summary:String,val usableFields:Int,
    val crowdedLongs:Boolean,val crowdedShorts:Boolean
)

/** Public USDⓈ-M positioning context; sampled ratios are not market-wide probabilities. */
internal object FuturesPositioningIntelligence {
    const val MAX_SNAPSHOT_AGE_MS=180_000L
    fun evaluate(side:String,snapshot:FuturesPositioningSnapshot?,nowMs:Long,priceChangePct:Double?=null):PositioningAssessment {
        if(side!="LONG" && side!="SHORT") return PositioningAssessment(0.0,"positioning unavailable · invalid side",0,false,false)
        val row=snapshot
        if(row==null || row.observedAtMs<=0L || nowMs<row.observedAtMs || nowMs-row.observedAtMs>MAX_SNAPSHOT_AGE_MS)
            return PositioningAssessment(0.0,"positioning n/a or stale · neutral",0,false,false)
        var score=0.0; var usable=0; val notes=mutableListOf<String>()
        val ratio=row.globalLongShortAccountRatio
        val crowdedLongs=ratio?.isFinite()==true && ratio>1.35
        val crowdedShorts=ratio?.isFinite()==true && ratio<1.0/1.35
        if(ratio!=null && ratio.isFinite() && ratio>0.0) {
            usable++
            when {
                crowdedLongs && side=="LONG" -> { score-=1.5; notes+="long accounts crowded" }
                crowdedLongs && side=="SHORT" -> { score+=0.5; notes+="long accounts crowded" }
                crowdedShorts && side=="SHORT" -> { score-=1.5; notes+="short accounts crowded" }
                crowdedShorts && side=="LONG" -> { score+=0.5; notes+="short accounts crowded" }
                else -> notes+="account positioning balanced"
            }
        }
        val taker=row.takerBuySellRatio
        if(taker!=null && taker.isFinite() && taker>0.0) {
            usable++
            val signed=(taker-1.0)*(if(side=="LONG") 1.0 else -1.0)
            if(signed>=0.10) { score+=1.0; notes+="taker flow aligned" }
            else if(signed<=-0.10) { score-=1.0; notes+="taker flow opposed" }
        }
        val oi=row.openInterestChangePct; val move=priceChangePct
        if(oi!=null && oi.isFinite() && move!=null && move.isFinite()) {
            usable++; val signed=move*(if(side=="LONG") 1.0 else -1.0)
            when {
                oi>=0.10 && signed>=0.05 -> { score+=0.75; notes+="OI and price expansion aligned" }
                oi>=0.10 && signed<=-0.05 -> { score-=0.75; notes+="OI rising against setup" }
                oi<=-0.10 && signed>=0.05 -> { score+=0.25; notes+="OI flush with price holding" }
            }
        }
        val funding=row.fundingRatePct
        if(funding!=null && funding.isFinite()) {
            usable++
            when {
                funding>=0.05 && side=="LONG" -> { score-=0.75; notes+="positive funding crowd cost" }
                funding<=-0.05 && side=="SHORT" -> { score-=0.75; notes+="negative funding crowd cost" }
                kotlin.math.abs(funding)>=0.05 -> notes+="funding leans against opposing crowd"
            }
        }
        val premium=row.markIndexPremiumPct
        if(premium!=null && premium.isFinite()) {
            usable++; val signed=premium*(if(side=="LONG") 1.0 else -1.0)
            if(signed>=0.08) { score+=0.25; notes+="mark premium agrees" }
            else if(signed<=-0.08) { score-=0.25; notes+="mark premium opposed" }
        }
        val age=(nowMs-row.observedAtMs)/1000L
        return PositioningAssessment(score.coerceIn(-3.0,2.0),
            if(notes.isEmpty()) "positioning neutral" else "positioning: "+notes.joinToString(" · ")+" · ${age}s",
            usable,crowdedLongs,crowdedShorts)
    }
}
