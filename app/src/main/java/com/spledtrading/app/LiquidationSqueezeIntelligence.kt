package com.spledtrading.app

internal enum class SqueezePressure { SHORT_SQUEEZE, LONG_LIQUIDATION, BALANCED, UNKNOWN }
internal data class LiquidationSqueezeAssessment(
    val pressure: SqueezePressure,
    val scoreAdjustment: Double,
    val observedLongLiquidationNotional: Double,
    val observedShortLiquidationNotional: Double,
    val skew: Double?,
    val summary: String,
    val coverageWarning: String
)

/** Uses the partial force-order snapshots as soft context, never as a complete tape or trigger. */
internal object LiquidationSqueezeIntelligence {
    fun evaluate(side: String,flow: OrderFlowMetrics?): LiquidationSqueezeAssessment {
        fun unknown()=LiquidationSqueezeAssessment(SqueezePressure.UNKNOWN,0.0,0.0,0.0,null,
            "liquidation/squeeze unavailable · neutral","Partial force-order snapshots only; incomplete liquidation tape.")
        if(side !in setOf("LONG","SHORT") || flow==null || flow.liquidationSnapshotCount<=0) return unknown()
        val longs=flow.observedLongLiquidationNotional; val shorts=flow.observedShortLiquidationNotional
        if(!longs.isFinite() || !shorts.isFinite() || longs<0.0 || shorts<0.0 || longs+shorts<=0.0) return unknown()
        val skew=((shorts-longs)/(shorts+longs)).coerceIn(-1.0,1.0)
        val pressure=when { skew>=0.35->SqueezePressure.SHORT_SQUEEZE; skew<=-0.35->SqueezePressure.LONG_LIQUIDATION; else->SqueezePressure.BALANCED }
        val adjustment=when {
            pressure==SqueezePressure.SHORT_SQUEEZE && side=="LONG"->0.75
            pressure==SqueezePressure.SHORT_SQUEEZE && side=="SHORT"->-0.50
            pressure==SqueezePressure.LONG_LIQUIDATION && side=="SHORT"->0.75
            pressure==SqueezePressure.LONG_LIQUIDATION && side=="LONG"->-0.50
            else->0.0
        }
        return LiquidationSqueezeAssessment(pressure,adjustment,longs,shorts,skew,
            "observed ${pressure.name.lowercase().replace('_',' ')} · skew ${"%.2f".format(skew)} · snapshots ${flow.liquidationSnapshotCount}",
            "Partial force-order snapshots only; observed amounts are not total market liquidations.")
    }
}
