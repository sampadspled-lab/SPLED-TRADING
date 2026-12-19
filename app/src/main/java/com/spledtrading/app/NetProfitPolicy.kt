package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/** Cost model shared by signal planning, paper fills and take-profit evaluation. */
internal object NetProfitPolicy {
    const val ROUND_TRIP_FEE_PCT = 0.075
    const val FEE_PER_SIDE_RATE = 0.000375
    const val BASE_SLIPPAGE_PER_SIDE_RATE = 0.0005
    const val MAX_SPREAD_PCT = 0.12
    const val MIN_NET_PROFIT_PCT = 0.15
    const val MIN_ACTIONABLE_NET_TARGET_PCT = MIN_NET_PROFIT_PCT
    const val STRETCH_NET_PROFIT_PCT = 0.70

    fun effectiveSlippageRate(spreadPct: Double): Double? {
        if (!spreadPct.isFinite() || spreadPct < 0.0 || spreadPct > MAX_SPREAD_PCT) return null
        return BASE_SLIPPAGE_PER_SIDE_RATE + spreadPct / 200.0
    }

    fun estimatedRoundTripCostPct(spreadPct: Double): Double? {
        if (!spreadPct.isFinite() || spreadPct < 0.0 || spreadPct > MAX_SPREAD_PCT) return null
        return ROUND_TRIP_FEE_PCT + (2.0 * BASE_SLIPPAGE_PER_SIDE_RATE * 100.0) + spreadPct
    }

    /** Market exit price that produces the requested net return after both fees and exit slippage. */
    fun marketPriceForNetTarget(
        side: String,
        entryFillPrice: Double,
        targetNetPct: Double,
        feeRate: Double = FEE_PER_SIDE_RATE,
        exitSlippageRate: Double = BASE_SLIPPAGE_PER_SIDE_RATE
    ): Double? {
        if (!entryFillPrice.isFinite() || entryFillPrice <= 0.0 ||
            !targetNetPct.isFinite() || targetNetPct < 0.0 ||
            !feeRate.isFinite() || feeRate < 0.0 || feeRate >= 0.1 ||
            !exitSlippageRate.isFinite() || exitSlippageRate < 0.0 || exitSlippageRate >= 0.1
        ) return null
        val net = targetNetPct / 100.0
        val marketRatio = when (side) {
            "LONG" -> (1.0 + net + feeRate) / ((1.0 - exitSlippageRate) * (1.0 - feeRate))
            "SHORT" -> ((1.0 - feeRate) - net) / ((1.0 + exitSlippageRate) * (1.0 + feeRate))
            else -> return null
        }
        val target = entryFillPrice * marketRatio
        return target.takeIf { it.isFinite() && it > 0.0 }
    }

    /** Gross price movement required to realise a requested net return after fees and exit slippage. */
    fun grossMovePctForNetTarget(
        side: String,
        entryFillPrice: Double,
        targetNetPct: Double,
        feeRate: Double = FEE_PER_SIDE_RATE,
        exitSlippageRate: Double = BASE_SLIPPAGE_PER_SIDE_RATE
    ): Double? {
        if (!entryFillPrice.isFinite() || entryFillPrice <= 0.0) return null
        val marketTarget = marketPriceForNetTarget(
            side, entryFillPrice, targetNetPct, feeRate, exitSlippageRate
        ) ?: return null
        return (abs(marketTarget / entryFillPrice - 1.0) * 100.0)
            .takeIf { it.isFinite() && it > 0.0 }
    }

    /** Net P&L as a percentage of entry notional; entryFillPrice already includes entry slippage. */
    fun netReturnPct(
        side: String,
        entryFillPrice: Double,
        marketExitPrice: Double,
        feeRate: Double = FEE_PER_SIDE_RATE,
        exitSlippageRate: Double = BASE_SLIPPAGE_PER_SIDE_RATE
    ): Double? {
        if (!entryFillPrice.isFinite() || entryFillPrice <= 0.0 ||
            !marketExitPrice.isFinite() || marketExitPrice <= 0.0 ||
            !feeRate.isFinite() || feeRate < 0.0 ||
            !exitSlippageRate.isFinite() || exitSlippageRate < 0.0
        ) return null
        val exitFill = when (side) {
            "LONG" -> marketExitPrice * (1.0 - exitSlippageRate)
            "SHORT" -> marketExitPrice * (1.0 + exitSlippageRate)
            else -> return null
        }
        val grossReturn = when (side) {
            "LONG" -> (exitFill / entryFillPrice) - 1.0
            "SHORT" -> 1.0 - (exitFill / entryFillPrice)
            else -> return null
        }
        val totalFee = feeRate + (exitFill / entryFillPrice) * feeRate
        return ((grossReturn - totalFee) * 100.0).takeIf { it.isFinite() }
    }
}

