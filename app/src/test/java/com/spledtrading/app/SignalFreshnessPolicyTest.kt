package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class SignalFreshnessPolicyTest {
    @Test fun formingCandleIsNeverAcceptedAsClosed(){
        val now=1_000_000L
        assertFalse(SignalFreshnessPolicy.isCandleClosed(now+60_000L,now))
        assertFalse(SignalFreshnessPolicy.isCandleClosed(now-200L,now))
        assertTrue(SignalFreshnessPolicy.isCandleClosed(now-1_000L,now))
    }
    @Test fun sourceSignalHasBoundedFreshnessWindow(){
        val now=2_000_000L
        assertEquals(5L*60L*1000L,SignalFreshnessPolicy.MAX_SIGNAL_AGE_MS)
        assertTrue(SignalFreshnessPolicy.isFresh(now-4L*60L*1000L,now))
        assertFalse(SignalFreshnessPolicy.isFresh(now-SignalFreshnessPolicy.MAX_SIGNAL_AGE_MS-1L,now))
        assertFalse(SignalFreshnessPolicy.isFresh(now+1L,now))
        assertFalse(SignalFreshnessPolicy.isFresh(0L,now))
    }
    @Test fun oneMinuteSignalsExpireFasterThanFiveMinuteSignals(){
        val now=3_000_000L
        assertEquals(180_000L,SignalFreshnessPolicy.maxSignalAgeMsForTimeframe(1))
        assertTrue(SignalFreshnessPolicy.isFreshForTimeframe(now-60_000L,now,1))
        assertTrue(SignalFreshnessPolicy.isFreshForTimeframe(now-180_000L,now,1))
        assertFalse(SignalFreshnessPolicy.isFreshForTimeframe(now-180_001L,now,1))
        assertTrue(SignalFreshnessPolicy.isFreshForTimeframe(now-4L*60L*1000L,now,5))
    }
    @Test fun signalKeyIsStablePerSymbolAndClosedCandle(){
        assertEquals("BTCUSDT|12345",SignalFreshnessPolicy.signalKey(" btcusdt ",12345L))
        assertNotEquals(SignalFreshnessPolicy.signalKey("BTCUSDT",12345L),SignalFreshnessPolicy.signalKey("BTCUSDT",12346L))
        assertNull(SignalFreshnessPolicy.signalKey("BTCUSDT",0L))
        assertNull(SignalFreshnessPolicy.signalKey(" ",12345L))
    }
    @Test fun entryDriftRemainsBounded(){
        assertTrue(SignalFreshnessPolicy.isEntryDriftAcceptable(100.0,100.09))
        assertTrue(SignalFreshnessPolicy.isEntryDriftAcceptable(100.0,99.95))
        assertFalse(SignalFreshnessPolicy.isEntryDriftAcceptable(100.0,100.11))
        assertFalse(SignalFreshnessPolicy.isEntryDriftAcceptable(0.0,100.0))
    }
    @Test fun allowedEntryDriftScalesWithTimeframeAndTargetSize() {
        val oneMinuteLimit = SignalFreshnessPolicy.maxEntryDriftPctForTimeframe(1, 0.60)
        val fiveMinuteLimit = SignalFreshnessPolicy.maxEntryDriftPctForTimeframe(5, 0.60)
        assertTrue(oneMinuteLimit > SignalFreshnessPolicy.MAX_ENTRY_DRIFT_PCT)
        assertTrue(fiveMinuteLimit > oneMinuteLimit)
        assertTrue(SignalFreshnessPolicy.isEntryDriftAcceptable(100.0, 100.15, oneMinuteLimit))
        assertFalse(SignalFreshnessPolicy.isEntryDriftAcceptable(100.0, 100.25, oneMinuteLimit))
        assertTrue(SignalFreshnessPolicy.isEntryDriftAcceptable(100.0, 100.22, fiveMinuteLimit))
        assertFalse(SignalFreshnessPolicy.isEntryDriftAcceptable(100.0, 100.35, fiveMinuteLimit))
    }

    @Test fun priceMustRemainBetweenStopAndTarget(){
        assertTrue(SignalFreshnessPolicy.isPriceInsidePlan("LONG",100.0,99.0,101.0))
        assertFalse(SignalFreshnessPolicy.isPriceInsidePlan("LONG",98.9,99.0,101.0))
        assertFalse(SignalFreshnessPolicy.isPriceInsidePlan("LONG",101.0,99.0,101.0))
        assertTrue(SignalFreshnessPolicy.isPriceInsidePlan("SHORT",100.0,101.0,99.0))
        assertFalse(SignalFreshnessPolicy.isPriceInsidePlan("SHORT",101.1,101.0,99.0))
        assertFalse(SignalFreshnessPolicy.isPriceInsidePlan("BUY",100.0,99.0,101.0))
    }
    @Test fun paperRiskRequiresStopOnCorrectSide(){
        assertEquals(2.0,SignalFreshnessPolicy.riskAmount(100.0,98.0,"LONG",1.0)!!,1e-9)
        assertEquals(2.0,SignalFreshnessPolicy.riskAmount(100.0,102.0,"SHORT",1.0)!!,1e-9)
        assertNull(SignalFreshnessPolicy.riskAmount(100.0,101.0,"LONG",1.0))
        assertNull(SignalFreshnessPolicy.riskAmount(100.0,99.0,"SHORT",1.0))
    }
    @Test fun oneMinuteSignalAgeAllowsParallelFullUniverseScanButStillExpires() {
        assertTrue(SignalFreshnessPolicy.isFreshForTimeframe(1_000L, 181_000L, 1))
        assertFalse(SignalFreshnessPolicy.isFreshForTimeframe(1_000L, 181_001L, 1))
        assertTrue(SignalFreshnessPolicy.isFreshForTimeframe(1_000L, 301_000L, 5))
    }

}
