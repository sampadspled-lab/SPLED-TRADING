package com.spledtrading.app

import kotlin.math.min

internal data class ManualLiveSizingInput(
    val accountEquityInr: Double,
    val activeMarginInr: Double,
    val aggregateOpenRiskInr: Double,
    val usdtInr: Double,
    val entryPriceUsdt: Double,
    val stopPriceUsdt: Double,
    val side: String,
    val leverage: Double = 5.0,
    val maxLeverage: Double = 5.0,
    val maxRiskPerTradeInr: Double = 250.0,
    val maxAggregateRiskInr: Double = 750.0,
    val feeRatePerSide: Double = 0.000375,
    val stopExitSlippageRate: Double = 0.0005
)

internal data class ManualLiveSizingResult(
    val quantityBase: Double,
    val notionalUsdt: Double,
    val marginRequiredInr: Double,
    val stopFillPriceUsdt: Double,
    val estimatedStopRiskInr: Double,
    val riskBudgetInr: Double,
    val remainingAggregateRiskInr: Double,
    val effectiveStopRiskPctOfNotional: Double
)

internal data class ManualLiveSizingDecision(
    val result: ManualLiveSizingResult?,
    val rejectionReason: String?
) {
    val accepted: Boolean get() = result != null && rejectionReason == null
}

/**
 * Separate manual-live calculator. It does not affect the $350,000 virtual wallet
 * and does not place orders. The entry price must be the currently executable fill
 * estimate, and the FX rate must be supplied from a fresh USDT/INR conversion.
 */
internal object ManualLiveSizingPolicy {
    const val DEFAULT_EQUITY_INR = 12_000.0
    const val DEFAULT_MAX_RISK_PER_TRADE_INR = 250.0
    const val DEFAULT_MAX_AGGREGATE_RISK_INR = 750.0
    const val DEFAULT_MAX_LEVERAGE = 5.0
    const val DEFAULT_FEE_PER_SIDE_RATE = 0.000375
    const val DEFAULT_STOP_EXIT_SLIPPAGE_RATE = 0.0005

    fun calculate(input: ManualLiveSizingInput): ManualLiveSizingDecision {
        fun reject(reason: String) = ManualLiveSizingDecision(null, reason)

        val numeric = listOf(
            input.accountEquityInr, input.activeMarginInr, input.aggregateOpenRiskInr,
            input.usdtInr, input.entryPriceUsdt, input.stopPriceUsdt, input.leverage,
            input.maxLeverage, input.maxRiskPerTradeInr, input.maxAggregateRiskInr,
            input.feeRatePerSide, input.stopExitSlippageRate
        )
        if (numeric.any { !it.isFinite() }) return reject("non-finite sizing input")
        if (input.accountEquityInr <= 0.0) return reject("account equity must be positive")
        if (input.activeMarginInr < 0.0 || input.activeMarginInr >= input.accountEquityInr) {
            return reject("no free account margin")
        }
        if (input.aggregateOpenRiskInr < 0.0 || input.maxAggregateRiskInr <= 0.0 ||
            input.aggregateOpenRiskInr >= input.maxAggregateRiskInr
        ) return reject("aggregate open-risk limit reached")
        if (input.usdtInr <= 0.0) return reject("fresh USDT/INR conversion is required")
        if (input.entryPriceUsdt <= 0.0 || input.stopPriceUsdt <= 0.0) {
            return reject("entry and stop prices must be positive")
        }
        if (input.side != "LONG" && input.side != "SHORT") return reject("invalid trade side")
        if (input.maxLeverage !in 1.0..DEFAULT_MAX_LEVERAGE ||
            input.leverage !in 1.0..input.maxLeverage
        ) return reject("leverage exceeds the configured 5x cap")
        if (input.maxRiskPerTradeInr <= 0.0) return reject("per-trade risk budget must be positive")
        if (input.feeRatePerSide !in 0.0..0.01 ||
            input.stopExitSlippageRate !in 0.0..0.02
        ) return reject("invalid fee or slippage assumption")

        val stopFill = when (input.side) {
            "LONG" -> input.stopPriceUsdt * (1.0 - input.stopExitSlippageRate)
            else -> input.stopPriceUsdt * (1.0 + input.stopExitSlippageRate)
        }
        val grossStopLossFraction = when (input.side) {
            "LONG" -> (input.entryPriceUsdt - stopFill) / input.entryPriceUsdt
            else -> (stopFill - input.entryPriceUsdt) / input.entryPriceUsdt
        }
        if (!stopFill.isFinite() || stopFill <= 0.0 || !grossStopLossFraction.isFinite() ||
            grossStopLossFraction <= 0.0
        ) return reject("stop must be beyond entry in the protective direction")

        val exitToEntryRatio = stopFill / input.entryPriceUsdt
        val roundTripStopFeeFraction = input.feeRatePerSide * (1.0 + exitToEntryRatio)
        val riskFraction = grossStopLossFraction + roundTripStopFeeFraction
        if (!riskFraction.isFinite() || riskFraction <= 0.0) {
            return reject("cannot calculate fee-inclusive stop risk")
        }

        val aggregateRemaining = input.maxAggregateRiskInr - input.aggregateOpenRiskInr
        val riskBudget = min(input.maxRiskPerTradeInr, aggregateRemaining)
        val maxNotionalFromRisk = riskBudget / (riskFraction * input.usdtInr)
        val freeMargin = input.accountEquityInr - input.activeMarginInr
        val maxNotionalFromLeverage = freeMargin * input.leverage / input.usdtInr
        val notional = min(maxNotionalFromRisk, maxNotionalFromLeverage)
        if (!notional.isFinite() || notional <= 0.0) return reject("no valid position size under risk and leverage caps")

        val quantity = notional / input.entryPriceUsdt
        val requiredMargin = notional * input.usdtInr / input.leverage
        val stopRisk = notional * input.usdtInr * riskFraction
        if (listOf(quantity, requiredMargin, stopRisk).any { !it.isFinite() || it <= 0.0 }) {
            return reject("calculated position size is invalid")
        }
        if (stopRisk > input.maxRiskPerTradeInr + 1e-6 ||
            stopRisk + input.aggregateOpenRiskInr > input.maxAggregateRiskInr + 1e-6 ||
            requiredMargin > freeMargin + 1e-6
        ) return reject("calculated size exceeds a configured risk or margin limit")

        return ManualLiveSizingDecision(
            result = ManualLiveSizingResult(
                quantityBase = quantity,
                notionalUsdt = notional,
                marginRequiredInr = requiredMargin,
                stopFillPriceUsdt = stopFill,
                estimatedStopRiskInr = stopRisk,
                riskBudgetInr = riskBudget,
                remainingAggregateRiskInr = aggregateRemaining - stopRisk,
                effectiveStopRiskPctOfNotional = riskFraction * 100.0
            ),
            rejectionReason = null
        )
    }
}
