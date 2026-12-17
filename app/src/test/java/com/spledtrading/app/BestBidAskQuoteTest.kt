package com.spledtrading.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class BestBidAskQuoteTest {
    @Test
    fun longPaysAskAndShortReceivesBidWithOnlyResidualSlippageAdded() {
        val quote = BestBidAskQuote(99.90, 100.10, 10_000L)
        assertEquals(100.10, quote.entryQuotePrice("LONG")!!, 1e-9)
        assertEquals(99.90, quote.entryQuotePrice("SHORT")!!, 1e-9)
        assertEquals(100.15005, quote.estimatedEntryFillPrice("LONG", 0.0005)!!, 1e-9)
        assertEquals(99.85005, quote.estimatedEntryFillPrice("SHORT", 0.0005)!!, 1e-9)
    }

    @Test
    fun spreadIsCalculatedFromMidAndInvalidQuotesAreRejected() {
        val quote = BestBidAskQuote(99.90, 100.10, 10_000L)
        assertEquals(0.20, quote.spreadPct()!!, 1e-9)
        assertNull(BestBidAskQuote(100.10, 99.90, 10_000L).spreadPct())
        assertNull(BestBidAskQuote(Double.NaN, 100.0, 10_000L).spreadPct())
        assertNull(quote.entryQuotePrice("BUY"))
    }

    @Test
    fun staleOrFutureDatedBookQuoteIsRejected() {
        val quote = BestBidAskQuote(99.90, 100.10, 10_000L)
        assertTrue(quote.isFresh(14_999L))
        assertFalse(quote.isFresh(15_001L))
        assertFalse(quote.isFresh(9_999L))
    }
}
