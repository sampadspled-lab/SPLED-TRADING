package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class FuturesContractPolicyTest {
    @Test fun acceptsOnlyTradingUsdtMarginedPerpetuals() {
        assertTrue(FuturesContractPolicy.isEligibleUsdtPerpetual(
            "BTCUSDT", "BTC", "USDT", "USDT", "PERPETUAL", "TRADING"
        ))
        assertFalse(FuturesContractPolicy.isEligibleUsdtPerpetual(
            "BTCUSDT_202612", "BTC", "USDT", "USDT", "CURRENT_QUARTER", "TRADING"
        ))
        assertFalse(FuturesContractPolicy.isEligibleUsdtPerpetual(
            "BTCUSDT", "BTC", "USDT", "BUSD", "PERPETUAL", "TRADING"
        ))
        assertFalse(FuturesContractPolicy.isEligibleUsdtPerpetual(
            "BTCUSDT", "BTC", "USDT", "USDT", "PERPETUAL", "TRADING_HALT"
        ))
    }

    @Test fun excludesStableBasesAndLeveragedTokenSymbols() {
        assertFalse(FuturesContractPolicy.isEligibleUsdtPerpetual(
            "USDCUSDT", "USDC", "USDT", "USDT", "PERPETUAL", "TRADING"
        ))
        assertFalse(FuturesContractPolicy.isEligibleUsdtPerpetual(
            "BTCUPUSDT", "BTCUP", "USDT", "USDT", "PERPETUAL", "TRADING"
        ))
    }

    @Test fun openInterestDeltaRejectsInvalidValues() {
        assertEquals(10.0, FuturesContractPolicy.openInterestChangePct(100.0, 110.0)!!, 1e-9)
        assertEquals(-10.0, FuturesContractPolicy.openInterestChangePct(100.0, 90.0)!!, 1e-9)
        assertNull(FuturesContractPolicy.openInterestChangePct(0.0, 100.0))
        assertNull(FuturesContractPolicy.openInterestChangePct(Double.NaN, 100.0))
    }

    @Test fun markPremiumIsRelativeToIndexNotContractLastPrice() {
        assertEquals(0.10, FuturesContractPolicy.markPremiumPct(100.10, 100.0)!!, 1e-9)
        assertNull(FuturesContractPolicy.markPremiumPct(100.0, 0.0))
    }
}
