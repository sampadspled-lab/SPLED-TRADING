package com.spledtrading.app

import org.junit.Assert.*
import org.junit.Test

class UsdtInrRatePolicyTest {
    @Test fun acceptsPlausibleUsdInrReferenceRates() {
        assertTrue(UsdtInrRatePolicy.isValid(92.27))
        assertTrue(UsdtInrRatePolicy.isValid(100.0))
    }

    @Test fun rejectsMissingInvalidAndImplausibleRates() {
        assertFalse(UsdtInrRatePolicy.isValid(Double.NaN))
        assertFalse(UsdtInrRatePolicy.isValid(Double.POSITIVE_INFINITY))
        assertFalse(UsdtInrRatePolicy.isValid(0.0))
        assertFalse(UsdtInrRatePolicy.isValid(49.99))
        assertFalse(UsdtInrRatePolicy.isValid(150.01))
    }
}
