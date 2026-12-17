package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class CoreMarketIntelligenceTest {
    private fun candle(i:Int,close:Double,open:Double=close-0.05,high:Double=close+0.12,low:Double=close-0.12)=
        OhlcCandle(open,high,low,close,100.0,50.0,(i+1)*300_000L)
    private fun flatBars()=(0 until 30).map { candle(it,100.0,100.0,100.5,99.5) }
    private fun flow(longLiq:Double=0.0,shortLiq:Double=0.0,count:Int=0,
                     buyAbsorption:Boolean=false,sellAbsorption:Boolean=false,pressure:Double=0.0)=
        OrderFlowMetrics(
            observedAtMs=10_000L,bookAgeMs=100L,bestBidPrice=99.99,bestAskPrice=100.01,
            midPrice=100.0,spreadPct=0.02,depthImbalance=0.0,orderFlowImbalance=0.0,
            takerBuyRatio=0.5,signedTradePressure=pressure,micropriceBiasPct=0.0,
            potentialBuyAbsorption=buyAbsorption,potentialSellAbsorption=sellAbsorption,
            observedLongLiquidationNotional=longLiq,observedShortLiquidationNotional=shortLiq,
            observedLiquidationSkew=0.0,liquidationSnapshotCount=count,tradeCount=5
        )

    @Test fun positioningUsesFreshPublicRatiosAsSoftContextAndStaleDataIsNeutral() {
        val snap=FuturesPositioningSnapshot("BTCUSDT",1_000L,0.20,2.0,1.20,0.06,0.10)
        val long=FuturesPositioningIntelligence.evaluate("LONG",snap,2_000L,0.15)
        val short=FuturesPositioningIntelligence.evaluate("SHORT",snap,2_000L,0.15)
        val uncrowded=FuturesPositioningIntelligence.evaluate("LONG",snap.copy(globalLongShortAccountRatio=1.0),2_000L,0.15)
        assertEquals(5,long.usableFields)
        assertTrue(long.crowdedLongs)
        assertTrue(uncrowded.scoreAdjustment>long.scoreAdjustment)
        assertTrue(long.scoreAdjustment>short.scoreAdjustment)
        val stale=FuturesPositioningIntelligence.evaluate("LONG",snap,400_000L,0.15)
        assertEquals(0.0,stale.scoreAdjustment,0.0)
        assertEquals(0,stale.usableFields)
    }

    @Test fun regimesSeparateDirectionalTrendAndQuietRange() {
        val trend=(0 until 50).map { i -> candle(i,100.0+i*0.20,100.0+i*0.20-0.05,100.0+i*0.20+0.10,100.0+i*0.20-0.10) }
        assertEquals(MarketRegime.TRENDING_UP,MarketRegimeClassifier.classify(trend).regime)
        val range=(0 until 50).map { i ->
            val close=if(i%2==0)100.05 else 99.95
            candle(i,close,close,100.15,99.85)
        }
        assertEquals(MarketRegime.RANGE_BOUND,MarketRegimeClassifier.classify(range).regime)
    }

    @Test fun sweepReclaimAndFailedBreakoutAreDistinctSetups() {
        val bars=flatBars().dropLast(1)+candle(30,100.2,99.7,100.3,98.8)
        val setups=PriceStructureSetupEngine.detect(bars,"LONG")
        assertTrue(setups.any { it.type==PriceSetupType.SWEEP_RECLAIM })
        assertTrue(setups.any { it.type==PriceSetupType.FAILED_BREAKOUT_REVERSAL })
        assertTrue(setups.all { it.invalidationPrice<it.triggerPrice && it.objectivePrice>it.triggerPrice })
    }

    @Test fun breakoutRetestAndTrendContinuationHaveSeparateLabels() {
        val initial=(0 until 28).map { candle(it,100.0,100.0,100.5,99.5) }
        val breakout=initial+candle(28,100.8,100.4,101.0,100.3)+candle(29,100.75,100.6,100.9,100.5)
        assertTrue(PriceStructureSetupEngine.detect(breakout,"LONG").any { it.type==PriceSetupType.BREAKOUT_RETEST })
        val trend=(0 until 39).map { i ->
            val close=100.0+i*0.20
            candle(i,close,close-0.05,close+0.10,close-0.10)
        }+candle(39,108.0,107.85,108.1,107.4)
        assertTrue(PriceStructureSetupEngine.detect(trend,"LONG").any { it.type==PriceSetupType.TREND_CONTINUATION })
    }

    @Test fun freshOrderFlowCanIdentifyAbsorptionButMissingFlowCannot() {
        val bars=flatBars().dropLast(1)+candle(30,100.1,100.0,100.3,99.7)
        val withFlow=PriceStructureSetupEngine.detect(bars,"LONG",flow(buyAbsorption=true,pressure=-0.4))
        assertTrue(withFlow.any { it.type==PriceSetupType.ABSORPTION_REVERSAL })
        val without=PriceStructureSetupEngine.detect(bars,"LONG",null)
        assertFalse(without.any { it.type==PriceSetupType.ABSORPTION_REVERSAL })
    }

    @Test fun liquidationSkewIsLabelledAsPartialContextAndNotAStandaloneEntry() {
        val assessment=LiquidationSqueezeIntelligence.evaluate("LONG",flow(longLiq=100.0,shortLiq=900.0,count=4))
        assertEquals(SqueezePressure.SHORT_SQUEEZE,assessment.pressure)
        assertTrue(assessment.scoreAdjustment>0.0)
        assertTrue(assessment.coverageWarning.contains("Partial"))
        assertEquals(SqueezePressure.UNKNOWN,LiquidationSqueezeIntelligence.evaluate("LONG",null).pressure)
    }

    @Test fun crossAssetComparisonRequiresAlignedCloseTimestamps() {
        val asset=(0 until 7).map { candle(it,100.0+it*1.0) }
        val btc=(0 until 7).map { candle(it,100.0+it*0.4) }
        val eth=(0 until 7).map { candle(it,100.0+it*0.5) }
        val aligned=CrossAssetIntelligence.evaluate("LONG",asset,btc,eth)
        assertNotNull(aligned.relativeReturnPct)
        assertTrue(aligned.scoreAdjustment>0.0)
        val missing=CrossAssetIntelligence.evaluate("LONG",asset,btc,emptyList())
        assertEquals(0.0,missing.scoreAdjustment,0.0)
    }

    @Test fun economicEventGateOnlyUsesEventsKnownAtEvaluationTime() {
        val now=1_000_000L
        val event=EconomicEventSnapshot("CPI","Inflation release",EconomicEventImpact.HIGH,now+5*60_000L,now-60_000L)
        assertTrue(EconomicEventProtection.evaluate(now,listOf(event)).blockNewEntry)
        val notYetPublished=event.copy(publishedAtMs=now+1L)
        assertFalse(EconomicEventProtection.evaluate(now,listOf(notYetPublished)).blockNewEntry)
        assertFalse(EconomicEventProtection.evaluate(now,emptyList()).blockNewEntry)
    }
}
