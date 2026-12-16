package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class ContractUniverseRankingPolicyTest {
    @Test fun liquidTightSpreadContractRanksAboveIlliquidWideSpreadPump() {
        val liquid = ContractUniverseRankingPolicy.score(
            quoteVolume = 8_000_000_000.0,
            maxQuoteVolume = 8_000_000_000.0,
            dailyRangePct = 7.0,
            dailyMovePct = 3.0,
            spreadPct = 0.008
        )
        val illiquidPump = ContractUniverseRankingPolicy.score(
            quoteVolume = 1_200_000.0,
            maxQuoteVolume = 8_000_000_000.0,
            dailyRangePct = 40.0,
            dailyMovePct = 35.0,
            spreadPct = 0.075
        )
        assertTrue(liquid > illiquidPump)
    }

    @Test fun spreadQualityReducesPriorityWithoutMutatingSignalValidity() {
        val tight = ContractUniverseRankingPolicy.score(10_000_000.0, 100_000_000.0, 8.0, 7.0, 0.01)
        val wide = ContractUniverseRankingPolicy.score(10_000_000.0, 100_000_000.0, 8.0, 7.0, 0.075)
        assertTrue(tight > wide)
        assertTrue(tight in 0.0..100.0)
        assertTrue(wide in 0.0..100.0)
    }

    @Test fun missingSpreadIsNotTreatedAsGoodLiquidity() {
        val missing = ContractUniverseRankingPolicy.score(10_000_000.0, 100_000_000.0, 8.0, 7.0, null)
        val tight = ContractUniverseRankingPolicy.score(10_000_000.0, 100_000_000.0, 8.0, 7.0, 0.01)
        assertTrue(tight > missing)
    }

    @Test fun invalidMarketValuesCannotProducePriority() {
        assertEquals(0.0, ContractUniverseRankingPolicy.score(Double.NaN, 100.0, 5.0, 2.0, 0.01), 1e-12)
        assertEquals(0.0, ContractUniverseRankingPolicy.score(10.0, 0.0, 5.0, 2.0, 0.01), 1e-12)
        assertEquals(0.0, ContractUniverseRankingPolicy.score(10.0, 100.0, -1.0, 2.0, 0.01), 1e-12)
    }
}
