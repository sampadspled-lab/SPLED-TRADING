package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.floor

internal data class ExecutionEconomicsInput(
    val side: String,val entryFillPrice: Double,val exitMarketPrice: Double,val quantity: Double,
    val feeRatePerSide: Double=NetProfitPolicy.FEE_PER_SIDE_RATE,
    val exitSlippageRate: Double=NetProfitPolicy.BASE_SLIPPAGE_PER_SIDE_RATE,
    val fundingPnlUsdt: Double=0.0
)
internal data class ExecutionEconomicsResult(
    val entryNotionalUsdt: Double,val exitFillPrice: Double,val grossPnlUsdt: Double,
    val entryFeeUsdt: Double,val exitFeeUsdt: Double,val fundingPnlUsdt: Double,
    val netPnlUsdt: Double,val netReturnPct: Double
)

/** Side-aware fills, both fees, exit slippage and realised funding. */
internal object ExecutionEconomicsPolicy {
    fun estimate(input: ExecutionEconomicsInput): ExecutionEconomicsResult? {
        val v=listOf(input.entryFillPrice,input.exitMarketPrice,input.quantity,input.feeRatePerSide,input.exitSlippageRate,input.fundingPnlUsdt)
        if(input.side !in setOf("LONG","SHORT") || v.any { !it.isFinite() } ||
            input.entryFillPrice<=0.0 || input.exitMarketPrice<=0.0 || input.quantity<=0.0 ||
            input.feeRatePerSide<0.0 || input.feeRatePerSide>=0.1 || input.exitSlippageRate<0.0 || input.exitSlippageRate>=0.1) return null
        val exitFill=if(input.side=="LONG") input.exitMarketPrice*(1.0-input.exitSlippageRate)
            else input.exitMarketPrice*(1.0+input.exitSlippageRate)
        val dir=if(input.side=="LONG") 1.0 else -1.0
        val entryNotional=input.entryFillPrice*input.quantity
        val exitNotional=exitFill*input.quantity
        val gross=(exitFill-input.entryFillPrice)*input.quantity*dir
        val entryFee=entryNotional*input.feeRatePerSide
        val exitFee=exitNotional*input.feeRatePerSide
        val net=gross-entryFee-exitFee+input.fundingPnlUsdt
        val pct=net/entryNotional*100.0
        if(listOf(exitFill,entryNotional,gross,entryFee,exitFee,net,pct).any { !it.isFinite() } || entryNotional<=0.0) return null
        return ExecutionEconomicsResult(entryNotional,exitFill,gross,entryFee,exitFee,input.fundingPnlUsdt,net,pct)
    }
    fun roundDownToStep(value: Double,step: Double): Double? {
        if(!value.isFinite() || !step.isFinite() || value<=0.0 || step<=0.0) return null
        return (floor(value/step+1e-10)*step).takeIf { it.isFinite() && it>0.0 }
    }
    fun roundPrice(price: Double,tick: Double,roundUp: Boolean): Double? {
        if(!price.isFinite() || !tick.isFinite() || price<=0.0 || tick<=0.0) return null
        val units=price/tick
        val rounded=if(roundUp) kotlin.math.ceil(units-1e-10) else floor(units+1e-10)
        return (rounded*tick).takeIf { it.isFinite() && it>0.0 }
    }
}
