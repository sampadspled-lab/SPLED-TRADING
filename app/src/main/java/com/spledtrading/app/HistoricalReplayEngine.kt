package com.spledtrading.app

import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min

internal enum class ReplayExitReason { TARGET, STOP, MAX_HOLD, END_OF_DATA }
internal data class ReplaySignal(
    val signalBarIndex: Int,val side: String,val plannedStop: Double,val plannedTarget: Double,
    val quantity: Double=1.0,val fundingPnlUsdt: Double=0.0
)
internal data class ReplayTrade(
    val side: String,val entryBarIndex: Int,val exitBarIndex: Int,val entryFillPrice: Double,
    val exitMarketPrice: Double,val exitReason: ReplayExitReason,val netPnlUsdt: Double,
    val netReturnPct: Double,val maximumAdverseExcursionPct: Double,
    val maximumFavorableExcursionPct: Double,val targetHit: Boolean,val stopFirst: Boolean,
    val touchedGross030Pct: Boolean
)
internal data class HistoricalReplayReport(
    val trades: List<ReplayTrade>,val tradeCount: Int,val targetHits: Int,
    val stopFirstCount: Int,val gross030Touches: Int,val netWins: Int,
    val netWinRatePct: Double?,val averageNetPct: Double?,val profitFactor: Double?,
    val maximumDrawdownPct: Double?,val averageMaePct: Double?,val averageMfePct: Double?,
    val note: String
)

/**
 * Signal at bar i enters only at bar i+1 open. If a candle hits both stop and target,
 * stop is assumed first. OHLC cannot model queue position, partial fills or true intrabar path.
 */
internal object HistoricalReplayEngine {
    fun replay(
        bars: List<OhlcCandle>,signals: List<ReplaySignal>,barDurationMs: Long,
        maximumHoldingMs: Long=PaperExitDecisionPolicy.MAX_HOLDING_TIME_MS,
        feeRatePerSide: Double=NetProfitPolicy.FEE_PER_SIDE_RATE,
        slippageRatePerSide: Double=NetProfitPolicy.BASE_SLIPPAGE_PER_SIDE_RATE
    ): HistoricalReplayReport {
        val trades=mutableListOf<ReplayTrade>()
        if(barDurationMs<=0L || maximumHoldingMs<=0L || feeRatePerSide<0.0 || slippageRatePerSide<0.0 ||
            bars.size<2 || bars.any { !valid(it) })
            return report(emptyList(),"invalid replay inputs · chronological valid OHLCV required")
        val ordered=signals.filter { it.signalBarIndex in 0 until bars.lastIndex && it.side in setOf("LONG","SHORT") &&
            it.plannedStop.isFinite() && it.plannedStop>0.0 && it.plannedTarget.isFinite() && it.plannedTarget>0.0 &&
            it.quantity.isFinite() && it.quantity>0.0 && it.fundingPnlUsdt.isFinite() }.sortedBy { it.signalBarIndex }
        var lastExit=-1
        for(s in ordered) {
            val entryIndex=s.signalBarIndex+1
            if(entryIndex>=bars.size || entryIndex<=lastExit) continue
            val open=bars[entryIndex].open
            val entry=if(s.side=="LONG") open*(1.0+slippageRatePerSide) else open*(1.0-slippageRatePerSide)
            val stopOk=if(s.side=="LONG") s.plannedStop<entry else s.plannedStop>entry
            val targetOk=if(s.side=="LONG") s.plannedTarget>entry else s.plannedTarget<entry
            if(!entry.isFinite() || entry<=0.0 || !stopOk || !targetOk) continue
            val maxBars=max(1,ceil(maximumHoldingMs.toDouble()/barDurationMs.toDouble()).toInt())
            val expiryIndex=entryIndex+maxBars
            val lastManagedIndex=min(bars.lastIndex,expiryIndex-1)
            var exitIndex=lastManagedIndex
            var exitPrice=bars[lastManagedIndex].close
            var reason=if(expiryIndex>bars.lastIndex) ReplayExitReason.END_OF_DATA else ReplayExitReason.MAX_HOLD
            var targetHit=false
            var stopFirst=false
            var mae=0.0; var mfe=0.0; var touch030=false
            for(i in entryIndex..lastManagedIndex) {
                val b=bars[i]
                val adverse=if(s.side=="LONG") (entry-b.low)/entry*100.0 else (b.high-entry)/entry*100.0
                val favorable=if(s.side=="LONG") (b.high-entry)/entry*100.0 else (entry-b.low)/entry*100.0
                mae=max(mae,max(0.0,adverse)); mfe=max(mfe,max(0.0,favorable))
                val gapStop=if(s.side=="LONG") b.open<=s.plannedStop else b.open>=s.plannedStop
                val gapTarget=if(s.side=="LONG") b.open>=s.plannedTarget else b.open<=s.plannedTarget
                val hitStop=if(s.side=="LONG") b.low<=s.plannedStop else b.high>=s.plannedStop
                val hitTarget=if(s.side=="LONG") b.high>=s.plannedTarget else b.low<=s.plannedTarget
                when {
                    gapStop || (hitStop && hitTarget) -> {
                        exitIndex=i; exitPrice=if(gapStop) b.open else s.plannedStop
                        reason=ReplayExitReason.STOP; stopFirst=true; break
                    }
                    gapTarget || hitTarget -> {
                        exitIndex=i; exitPrice=if(gapTarget) b.open else s.plannedTarget
                        reason=ReplayExitReason.TARGET; targetHit=true; break
                    }
                }
                if(favorable>=0.30) touch030=true
            }
            if(reason==ReplayExitReason.MAX_HOLD && expiryIndex<=bars.lastIndex) {
                exitIndex=expiryIndex
                exitPrice=bars[expiryIndex].open
            }
            if(reason==ReplayExitReason.TARGET && mfe>=0.30) touch030=true
            val economics=ExecutionEconomicsPolicy.estimate(ExecutionEconomicsInput(
                s.side,entry,exitPrice,s.quantity,feeRatePerSide,slippageRatePerSide,s.fundingPnlUsdt))
                ?:continue
            trades+=ReplayTrade(s.side,entryIndex,exitIndex,entry,exitPrice,reason,economics.netPnlUsdt,
                economics.netReturnPct,mae,mfe,targetHit,stopFirst,touch030)
            lastExit=exitIndex
        }
        return report(trades,"OHLCV proxy replay · next-bar-open entry · stop-first same-bar rule · no L2/queue/partial-fill reconstruction")
    }

    private fun report(t: List<ReplayTrade>,note: String): HistoricalReplayReport {
        val wins=t.count { it.netPnlUsdt>0.0 }
        val gains=t.filter { it.netPnlUsdt>0.0 }.sumOf { it.netPnlUsdt }
        val losses=t.filter { it.netPnlUsdt<0.0 }.sumOf { -it.netPnlUsdt }
        var equity=1.0; var peak=1.0; var dd=0.0
        t.forEach { x -> equity*=1.0+x.netReturnPct/100.0; peak=max(peak,equity); if(peak>0.0) dd=max(dd,(peak-equity)/peak*100.0) }
        return HistoricalReplayReport(t,t.size,t.count { it.targetHit },t.count { it.stopFirst },
            t.count { it.touchedGross030Pct },wins,
            if(t.isEmpty()) null else wins.toDouble()/t.size*100.0,
            t.map { it.netReturnPct }.average().takeIf { t.isNotEmpty() },
            if(losses>1e-12) gains/losses else null,if(t.isEmpty()) null else dd,
            t.map { it.maximumAdverseExcursionPct }.average().takeIf { t.isNotEmpty() },
            t.map { it.maximumFavorableExcursionPct }.average().takeIf { t.isNotEmpty() },note)
    }
    private fun valid(c: OhlcCandle): Boolean =
        listOf(c.open,c.high,c.low,c.close,c.volume).all { it.isFinite() } &&
            c.open>0.0 && c.low>0.0 && c.volume>=0.0 &&
            c.high>=max(c.open,c.close) && c.low<=min(c.open,c.close)
}
