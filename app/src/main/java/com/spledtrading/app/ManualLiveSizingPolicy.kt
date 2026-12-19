package com.spledtrading.app

internal data class ManualLiveSizingInput(
    val accountEquityInr:Double,val activeMarginInr:Double,val aggregateOpenRiskInr:Double,
    val usdtInr:Double,val entryPriceUsdt:Double,val stopPriceUsdt:Double,val side:String,
    val leverage:Double=5.0,val maxLeverage:Double=5.0,
    val feeRatePerSide:Double=0.000375,val stopExitSlippageRate:Double=0.0005
)
internal data class ManualLiveSizingResult(
    val quantityBase:Double,val notionalUsdt:Double,val marginRequiredInr:Double,
    val stopFillPriceUsdt:Double,val estimatedStopRiskInr:Double,
    val effectiveStopRiskPctOfNotional:Double
)
internal data class ManualLiveSizingDecision(val result:ManualLiveSizingResult?,val rejectionReason:String?) {
    val accepted:Boolean get()=result!=null && rejectionReason==null
}

/** Manual worksheet only; no fixed rupee stop-risk or aggregate-risk budget is imposed. */
internal object ManualLiveSizingPolicy {
    const val DEFAULT_EQUITY_INR=12_000.0
    const val DEFAULT_MAX_LEVERAGE=5.0
    const val DEFAULT_FEE_PER_SIDE_RATE=0.000375
    const val DEFAULT_STOP_EXIT_SLIPPAGE_RATE=0.0005

    fun calculate(input:ManualLiveSizingInput):ManualLiveSizingDecision {
        fun reject(s:String)=ManualLiveSizingDecision(null,s)
        val nums=listOf(input.accountEquityInr,input.activeMarginInr,input.aggregateOpenRiskInr,input.usdtInr,
            input.entryPriceUsdt,input.stopPriceUsdt,input.leverage,input.maxLeverage,input.feeRatePerSide,input.stopExitSlippageRate)
        if(nums.any { !it.isFinite() }) return reject("non-finite sizing input")
        if(input.accountEquityInr<=0.0) return reject("account equity must be positive")
        if(input.activeMarginInr<0.0 || input.activeMarginInr>=input.accountEquityInr) return reject("no free account margin")
        if(input.aggregateOpenRiskInr<0.0) return reject("informational open-risk value cannot be negative")
        if(input.usdtInr<=0.0) return reject("fresh USDT/INR conversion is required")
        if(input.entryPriceUsdt<=0.0 || input.stopPriceUsdt<=0.0) return reject("entry and stop prices must be positive")
        if(input.side!="LONG" && input.side!="SHORT") return reject("invalid trade side")
        if(input.maxLeverage !in 1.0..DEFAULT_MAX_LEVERAGE || input.leverage !in 1.0..input.maxLeverage)
            return reject("leverage exceeds the configured 5x cap")
        if(input.feeRatePerSide !in 0.0..0.01 || input.stopExitSlippageRate !in 0.0..0.02)
            return reject("invalid fee or slippage assumption")
        val stopFill=if(input.side=="LONG") input.stopPriceUsdt*(1.0-input.stopExitSlippageRate)
            else input.stopPriceUsdt*(1.0+input.stopExitSlippageRate)
        val grossRisk=if(input.side=="LONG") (input.entryPriceUsdt-stopFill)/input.entryPriceUsdt
            else (stopFill-input.entryPriceUsdt)/input.entryPriceUsdt
        if(!stopFill.isFinite() || stopFill<=0.0 || !grossRisk.isFinite() || grossRisk<=0.0)
            return reject("stop must be beyond entry in the protective direction")
        val feeFraction=input.feeRatePerSide*(1.0+stopFill/input.entryPriceUsdt)
        val totalRisk=grossRisk+feeFraction
        if(!totalRisk.isFinite() || totalRisk<=0.0) return reject("cannot estimate fee-inclusive stop risk")
        val freeMargin=input.accountEquityInr-input.activeMarginInr
        val notional=freeMargin*input.leverage/input.usdtInr
        if(!notional.isFinite() || notional<=0.0) return reject("no available margin for position")
        val quantity=notional/input.entryPriceUsdt
        val margin=notional*input.usdtInr/input.leverage
        val risk=notional*input.usdtInr*totalRisk
        if(listOf(quantity,margin,risk).any { !it.isFinite() || it<=0.0 } || margin>freeMargin+1e-6)
            return reject("calculated position size is invalid")
        return ManualLiveSizingDecision(ManualLiveSizingResult(
            quantity,notional,margin,stopFill,risk,totalRisk*100.0
        ),null)
    }
}
