package com.spledtrading.app

/** Contract eligibility rules for the USDⓈ-M USDT-settled perpetual universe. */
internal object FuturesContractPolicy {
    private val excludedBaseAssets = setOf(
        "USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD", "USDE", "USDS", "USTC"
    )
    private val leveragedTokenSuffix = Regex("(UP|DOWN|BULL|BEAR|[235]L|[235]S)USDT$")

    fun isEligibleUsdtPerpetual(
        symbol: String,
        baseAsset: String,
        quoteAsset: String,
        marginAsset: String,
        contractType: String,
        status: String
    ): Boolean {
        val normalizedSymbol = symbol.trim().uppercase()
        val normalizedBase = baseAsset.trim().uppercase()
        return normalizedSymbol.isNotBlank() &&
            status == "TRADING" &&
            contractType == "PERPETUAL" &&
            quoteAsset == "USDT" &&
            marginAsset == "USDT" &&
            normalizedBase !in excludedBaseAssets &&
            !leveragedTokenSuffix.containsMatchIn(normalizedSymbol)
    }

    fun openInterestChangePct(previousValue: Double, latestValue: Double): Double? {
        if (!previousValue.isFinite() || !latestValue.isFinite() ||
            previousValue <= 0.0 || latestValue < 0.0
        ) return null
        val change = (latestValue / previousValue - 1.0) * 100.0
        return change.takeIf { it.isFinite() }
    }

    fun markPremiumPct(markPrice: Double, indexPrice: Double): Double? {
        if (!markPrice.isFinite() || !indexPrice.isFinite() ||
            markPrice <= 0.0 || indexPrice <= 0.0
        ) return null
        val premium = (markPrice / indexPrice - 1.0) * 100.0
        return premium.takeIf { it.isFinite() }
    }
}
