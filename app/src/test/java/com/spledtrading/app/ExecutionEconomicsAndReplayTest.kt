package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class ExecutionEconomicsAndReplayTest {
    private fun candle(open:Double,high:Double,low:Double,close:Double,index:Int)=
        OhlcCandle(open,high,low,close,100.0,50.0,(index+1)*300_000L)

    @Test fun bothFeesExitSlippageAndFundingAreIncluded() {
        val result=ExecutionEconomicsPolicy.estimate(
            ExecutionEconomicsInput("LONG",100.0,101.0,2.0,fundingPnlUsdt=0.10)
        )!!
        assertTrue(result.exitFillPrice<101.0)
        assertTrue(result.entryFeeUsdt>0.0)
        assertTrue(result.exitFeeUsdt>0.0)
        assertTrue(result.netPnlUsdt>0.0)
        assertEquals(result.netPnlUsdt/result.entryNotionalUsdt*100.0,result.netReturnPct,1e-12)
        assertEquals(0.0,ExecutionEconomicsPolicy.roundDownToStep(0.009,0.01)?:0.0,0.0)
        assertEquals(1.23,ExecutionEconomicsPolicy.roundDownToStep(1.239,0.01)!!,1e-9)
    }

    @Test fun executablePlanUsesCorrectSideQuoteFreshnessTickAndNetFloor() {
        val setup=PriceStructureSetup(PriceSetupType.SWEEP_RECLAIM,"LONG",100.0,99.8,101.5,85.0,"sweep")
        val quote=BestBidAskQuote(100.0,100.02,10_000L)
        val decision=ExecutableTradePlanPolicy.build(setup,quote,10_500L,0.01)
        assertTrue(decision.rejectionReason?:"",decision.accepted)
        val plan=decision.plan!!
        assertTrue(plan.entryFillPrice>quote.askPrice)
        assertTrue(plan.stopPrice<plan.entryFillPrice)
        assertTrue(plan.targetPrice>plan.entryFillPrice)
        assertTrue(plan.expectedNetPct>=NetProfitPolicy.MIN_NET_PROFIT_PCT)
        assertTrue(plan.netRewardRisk>=1.30)
        val stale=ExecutableTradePlanPolicy.build(setup,quote,30_000L,0.01)
        assertFalse(stale.accepted)
    }

    @Test fun planRejectsASetupWithoutEnoughStructuralRoom() {
        val setup=PriceStructureSetup(PriceSetupType.TREND_CONTINUATION,"LONG",100.0,99.8,100.25,75.0,"tight")
        val decision=ExecutableTradePlanPolicy.build(setup,BestBidAskQuote(100.0,100.01,1_000L),1_100L,0.01)
        assertFalse(decision.accepted)
        assertTrue(decision.rejectionReason!!.contains("structural room"))
    }

    @Test fun historicalReplayExitsAtTimeLimitOpenWithoutUsingPostExpiryExtremes() {
        val bars = listOf(
            OhlcCandle(100.0, 100.1, 99.9, 100.0, 100.0, 50.0, 59_999L),
            OhlcCandle(100.0, 100.2, 99.8, 100.05, 100.0, 50.0, 119_999L),
            OhlcCandle(100.05, 100.2, 99.9, 100.0, 100.0, 50.0, 179_999L),
            // At the 2-minute expiry open price is still inside the plan. Its later
            // high/low crosses both levels, but the position has already timed out.
            OhlcCandle(100.0, 102.0, 98.0, 100.5, 100.0, 50.0, 239_999L)
        )
        val report = HistoricalReplayEngine.replay(
            bars = bars,
            signals = listOf(ReplaySignal(0, "LONG", 99.0, 101.0)),
            barDurationMs = 60_000L,
            maximumHoldingMs = 120_000L,
            feeRatePerSide = 0.0,
            slippageRatePerSide = 0.0
        )
        val trade = report.trades.single()
        assertEquals(ReplayExitReason.MAX_HOLD, trade.exitReason)
        assertEquals(3, trade.exitBarIndex)
        assertEquals(100.0, trade.exitMarketPrice, 1e-9)
        assertFalse(trade.targetHit)
        assertFalse(trade.stopFirst)
        assertTrue(trade.maximumFavorableExcursionPct < 0.30)
    }

    @Test fun historicalReplayEntersNextBarAndAssumesStopFirstWhenBothSidesTrade() {
        val bars=listOf(
            candle(100.0,100.2,99.8,100.0,0),
            candle(100.0,101.5,98.5,100.5,1),
            candle(100.5,100.8,100.2,100.6,2)
        )
        val report=HistoricalReplayEngine.replay(
            bars,listOf(ReplaySignal(0,"LONG",99.0,101.0)),300_000L
        )
        assertEquals(1,report.tradeCount)
        val trade=report.trades.single()
        assertEquals(1,trade.entryBarIndex)
        assertEquals(ReplayExitReason.STOP,trade.exitReason)
        assertTrue(trade.stopFirst)
        assertFalse(trade.targetHit)
        assertEquals(1,report.stopFirstCount)
        assertTrue(report.note.contains("stop-first"))
    }
}
