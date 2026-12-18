package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.max

internal enum class MarketRegime { TRENDING_UP, TRENDING_DOWN, RANGE_BOUND, HIGH_VOLATILITY, TRANSITION, UNKNOWN }
internal data class MarketRegimeAssessment(
    val regime: MarketRegime,
    val directionalBias: Int,
    val atrPct: Double?,
    val atrExpansion: Double?,
    val efficiencyRatio: Double?,
    val summary: String
)

/** Causal classification on completed bars; it never treats regime labels as win probabilities. */
internal object MarketRegimeClassifier {
    fun classify(bars: List<OhlcCandle>): MarketRegimeAssessment {
        if(bars.size<35 || bars.takeLast(35).any { !valid(it) })
            return MarketRegimeAssessment(MarketRegime.UNKNOWN,0,null,null,null,"regime n/a · insufficient valid candles")
        val closes=bars.map { it.close }
        val recentAtr=atr(bars.takeLast(14))
        val baselineAtr=atr(bars.dropLast(14).takeLast(20))
        val atrPct=recentAtr/closes.last()*100.0
        val expansion=if(baselineAtr>1e-12) recentAtr/baselineAtr else null
        val window=closes.takeLast(21)
        val net=abs(window.last()-window.first())
        val path=window.zipWithNext().sumOf { abs(it.second-it.first) }
        val efficiency=if(path>1e-12) net/path else 0.0
        val fast=ema(closes,8)
        val slow=ema(closes,21)
        val priorSlow=ema(closes.dropLast(3),21)
        val gap=abs(fast-slow)/closes.last()*100.0
        val direction=when { fast>slow && slow>=priorSlow -> 1; fast<slow && slow<=priorSlow -> -1; else -> 0 }
        val regime=when {
            expansion!=null && expansion>=1.80 -> MarketRegime.HIGH_VOLATILITY
            direction==1 && efficiency>=0.34 && gap>=0.025 -> MarketRegime.TRENDING_UP
            direction==-1 && efficiency>=0.34 && gap>=0.025 -> MarketRegime.TRENDING_DOWN
            efficiency<=0.22 && (expansion==null || expansion<1.50) -> MarketRegime.RANGE_BOUND
            else -> MarketRegime.TRANSITION
        }
        val bias=when(regime) { MarketRegime.TRENDING_UP->1; MarketRegime.TRENDING_DOWN->-1; else->0 }
        return MarketRegimeAssessment(regime,bias,atrPct.takeIf { it.isFinite() },
            expansion?.takeIf { it.isFinite() },efficiency.takeIf { it.isFinite() },
            "regime ${regime.name.lowercase().replace('_',' ')} · ATR ${"%.3f".format(atrPct)}% · ER ${"%.2f".format(efficiency)}")
    }
    private fun atr(bars: List<OhlcCandle>): Double {
        if(bars.size<2) return 0.0
        return bars.drop(1).mapIndexed { i,c ->
            max(c.high-c.low,max(abs(c.high-bars[i].close),abs(c.low-bars[i].close)))
        }.average()
    }
    private fun ema(v: List<Double>,p: Int): Double {
        val k=2.0/(p+1.0); var e=v.take(p).average()
        for(i in p until v.size) e=v[i]*k+e*(1.0-k)
        return e
    }
    private fun valid(c: OhlcCandle): Boolean =
        listOf(c.open,c.high,c.low,c.close,c.volume).all { it.isFinite() } &&
            c.open>0.0 && c.low>0.0 && c.volume>=0.0 &&
            c.high>=max(c.open,c.close) && c.low<=minOf(c.open,c.close)
}
