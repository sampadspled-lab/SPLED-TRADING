package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class FundingPaymentPolicyTest {
    @Test fun positiveFundingIsPaidByLongAndReceivedByShort() {
        assertEquals(-9.2, FundingPaymentPolicy.paymentInr("LONG", 10_000.0, 0.00092)!!, 1e-9)
        assertEquals(9.2, FundingPaymentPolicy.paymentInr("SHORT", 10_000.0, 0.00092)!!, 1e-9)
    }

    @Test fun negativeFundingReversesThePaymentDirection() {
        assertEquals(5.0, FundingPaymentPolicy.paymentInr("LONG", 10_000.0, -0.0005)!!, 1e-9)
        assertEquals(-5.0, FundingPaymentPolicy.paymentInr("SHORT", 10_000.0, -0.0005)!!, 1e-9)
    }

    @Test fun settlementIsAppliedOnlyOnceAfterTheScheduledTime() {
        val due = 2_000_000L
        assertFalse(FundingPaymentPolicy.isDue(due, 0L, due - 1L))
        assertTrue(FundingPaymentPolicy.isDue(due, 0L, due))
        assertFalse(FundingPaymentPolicy.isDue(due, due, due + 1L))
        assertFalse(FundingPaymentPolicy.isDue(0L, 0L, due + 1L))
    }
}
