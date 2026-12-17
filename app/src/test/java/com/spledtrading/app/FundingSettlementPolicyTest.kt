package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class FundingSettlementPolicyTest {
    @Test fun positiveFundingIsPaidByLongAndReceivedByShort() {
        assertEquals(-5.0, FundingSettlementPolicy.cashflowUsdt("LONG", 1.0, 50_000.0, 0.0001)!!, 1e-9)
        assertEquals(5.0, FundingSettlementPolicy.cashflowUsdt("SHORT", 1.0, 50_000.0, 0.0001)!!, 1e-9)
    }

    @Test fun negativeFundingReversesTheCashflow() {
        assertEquals(5.0, FundingSettlementPolicy.cashflowUsdt("LONG", 1.0, 50_000.0, -0.0001)!!, 1e-9)
        assertEquals(-5.0, FundingSettlementPolicy.cashflowUsdt("SHORT", 1.0, 50_000.0, -0.0001)!!, 1e-9)
    }

    @Test fun invalidInputsNeverCreateFundingCashflow() {
        assertNull(FundingSettlementPolicy.cashflowUsdt("BUY", 1.0, 100.0, 0.001))
        assertNull(FundingSettlementPolicy.cashflowUsdt("LONG", 0.0, 100.0, 0.001))
        assertNull(FundingSettlementPolicy.cashflowUsdt("LONG", 1.0, Double.NaN, 0.001))
        assertNull(FundingSettlementPolicy.cashflowUsdt("SHORT", 1.0, 100.0, Double.NaN))
    }
}
