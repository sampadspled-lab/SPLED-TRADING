package com.spledtrading.app

import kotlin.math.floor
import kotlin.math.min

internal data class ManualTradeSize(
    val quantity: Double,
    val notionalInr: Double,
    val marginInr: Double,
    val estimatedStopRiskInr: Double,
    val leverage: Double
)

/**
 * Conservative manual-execution sizing guide. It never sends orders.
 * Reserves the ₹12,000 account across five slots and sizes quantity from structural-stop loss.
 */
internal object ManualRiskSizingPolicy {
    const val CAPITAL_INR = 12_000.0
    const val MAX_LEVERAGE = 5.0
    const val MAX_OPEN_POSITIONS = 5
    const val MAX_RISK_PER_TRADE_INR = 250.0
    const val MAX_AGGREGATE_OPEN_RISK_INR = 750.0
    const val SLOT_RISK_BUDGET_INR = MAX_AGGREGATE_OPEN_RISK_INR / MAX_OPEN_POSITIONS
    const val SLOT_MARGIN_BUDGET_INR = CAPITAL_INR / MAX_OPEN_POSITIONS
    const val SLOT_NOTIONAL_CAP_INR = SLOT_MARGIN_BUDGET_INR * MAX_LEVERAGE

    fun plan(
        entry: Double,
        stop: Double,
        side: String,
        usdtInrRate: Double,
        spreadPct: Double,
        quantityStepSize: Double,
        minQuantity: Double,
        feePerSideRate: Double = NetProfitPolicy.FEE_PER_SIDE_RATE
    ): ManualTradeSize? {
        if (!entry.isFinite() || entry <= 0.0 || !stop.isFinite() || stop <= 0.0 ||
            !usdtInrRate.isFinite() || usdtInrRate <= 0.0 ||
            !quantityStepSize.isFinite() || quantityStepSize <= 0.0 ||
            !minQuantity.isFinite() || minQuantity < 0.0 ||
            !feePerSideRate.isFinite() || feePerSideRate < 0.0
        ) return null
        val slippage = NetProfitPolicy.effectiveSlippageRate(spreadPct) ?: return null
        val stopOnCorrectSide = when (side) {
            "LONG" -> stop < entry
            "SHORT" -> stop > entry
            else -> false
        }
        if (!stopOnCorrectSide) return null
        val stopExit = when (side) {
            "LONG" -> stop * (1.0 - slippage)
            "SHORT" -> stop * (1.0 + slippage)
            else -> return null
        }
        val priceLossPerUnitInr = kotlin.math.abs(entry - stopExit) * usdtInrRate
        val feesPerUnitInr = (entry + stopExit) * usdtInrRate * feePerSideRate
        val riskPerUnitInr = priceLossPerUnitInr + feesPerUnitInr
        if (!riskPerUnitInr.isFinite() || riskPerUnitInr <= 0.0) return null

        val riskBudget = min(MAX_RISK_PER_TRADE_INR, SLOT_RISK_BUDGET_INR)
        val qtyByRisk = riskBudget / riskPerUnitInr
        val qtyByMargin = SLOT_NOTIONAL_CAP_INR / (entry * usdtInrRate)
        val rawQuantity = min(qtyByRisk, qtyByMargin)
        if (!rawQuantity.isFinite() || rawQuantity <= 0.0) return null

        // Round down, never up, to the exchange's market-order lot step.
        val quantity = floor(rawQuantity / quantityStepSize + 1e-12) * quantityStepSize
        if (!quantity.isFinite() || quantity <= 0.0 || quantity + 1e-12 < minQuantity) return null

        val notional = quantity * entry * usdtInrRate
        val margin = notional / MAX_LEVERAGE
        val estimatedRisk = quantity * riskPerUnitInr
        if (!notional.isFinite() || !margin.isFinite() || !estimatedRisk.isFinite() ||
            notional > SLOT_NOTIONAL_CAP_INR + 1e-6 ||
            margin > SLOT_MARGIN_BUDGET_INR + 1e-6 ||
            estimatedRisk > riskBudget + 1e-6
        ) return null
        return ManualTradeSize(quantity, notional, margin, estimatedRisk, MAX_LEVERAGE)
    }
}
