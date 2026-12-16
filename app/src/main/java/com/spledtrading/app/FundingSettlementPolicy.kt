package com.spledtrading.app

/** Exact settlement record returned by Binance USDⓈ-M funding-rate history. */
internal data class FundingSettlement(
    val symbol: String,
    val fundingTimeMs: Long,
    val fundingRate: Double,
    val markPrice: Double
)

/** Converts the exchange's funding charge into a position-side cashflow in USDT. */
internal object FundingSettlementPolicy {
    fun cashflowUsdt(
        side: String,
        quantity: Double,
        settlementMarkPrice: Double,
        fundingRate: Double
    ): Double? {
        if (side != "LONG" && side != "SHORT") return null
        if (!quantity.isFinite() || quantity <= 0.0) return null
        if (!settlementMarkPrice.isFinite() || settlementMarkPrice <= 0.0) return null
        if (!fundingRate.isFinite()) return null
        val payment = quantity * settlementMarkPrice * fundingRate
        val cashflow = if (side == "LONG") -payment else payment
        return cashflow.takeIf { it.isFinite() }
    }
}
