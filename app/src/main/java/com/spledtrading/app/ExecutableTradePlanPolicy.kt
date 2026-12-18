package com.spledtrading.app

internal data class ExecutableTradePlan(
    val side: String,val entryFillPrice: Double,val stopPrice: Double,val targetPrice: Double,
    val spreadPct: Double,val expectedNetPct: Double,val netStopRiskPct: Double,
    val netRewardRisk: Double,val setupType: PriceSetupType
)
internal data class ExecutablePlanDecision(val plan: ExecutableTradePlan?,val rejectionReason: String?) {
    val accepted: Boolean get()=plan!=null && rejectionReason==null
}

/** Translates a structural setup into a fresh, fee-aware marketable plan without rupee risk caps. */
internal object ExecutableTradePlanPolicy {
    fun build(
        setup: PriceStructureSetup,quote: BestBidAskQuote,nowMs: Long,tickSize: Double,
        minNetPct: Double=NetProfitPolicy.MIN_NET_PROFIT_PCT,
        stretchNetPct: Double=NetProfitPolicy.STRETCH_NET_PROFIT_PCT,
        minNetRewardRisk: Double=1.30
    ): ExecutablePlanDecision {
        fun reject(s: String)=ExecutablePlanDecision(null,s)
        if(setup.side !in setOf("LONG","SHORT")) return reject("invalid setup direction")
        if(!quote.isFresh(nowMs)) return reject("executable bid/ask quote is stale")
        if(!minNetPct.isFinite() || minNetPct<0.0 || !stretchNetPct.isFinite() ||
            stretchNetPct<minNetPct || !minNetRewardRisk.isFinite() || minNetRewardRisk<=0.0)
            return reject("invalid target or reward/risk input")
        val spread=quote.spreadPct()?:return reject("malformed bid/ask")
        val exitSlip=NetProfitPolicy.effectiveSlippageRate(spread)?:return reject("spread exceeds execution limit")
        val entry=quote.estimatedEntryFillPrice(setup.side,NetProfitPolicy.BASE_SLIPPAGE_PER_SIDE_RATE)
            ?:return reject("side-specific entry unavailable")
        val stop=ExecutionEconomicsPolicy.roundPrice(setup.invalidationPrice,tickSize,setup.side=="SHORT")
            ?:return reject("structural stop tick rounding failed")
        if(if(setup.side=="LONG") stop>=entry else stop<=entry) return reject("stop not beyond entry")
        val stopFill=if(setup.side=="LONG") stop*(1.0-exitSlip) else stop*(1.0+exitSlip)
        val stopRisk=if(setup.side=="LONG")
            ((entry-stopFill)/entry+NetProfitPolicy.FEE_PER_SIDE_RATE+(stopFill/entry)*NetProfitPolicy.FEE_PER_SIDE_RATE)*100.0
        else ((stopFill-entry)/entry+NetProfitPolicy.FEE_PER_SIDE_RATE+(stopFill/entry)*NetProfitPolicy.FEE_PER_SIDE_RATE)*100.0
        if(!stopRisk.isFinite() || stopRisk<=0.0) return reject("fee-inclusive stop risk invalid")
        val stretch=NetProfitPolicy.marketPriceForNetTarget(setup.side,entry,stretchNetPct,NetProfitPolicy.FEE_PER_SIDE_RATE,exitSlip)
            ?:return reject("stretch target cannot be priced")
        val floor=NetProfitPolicy.marketPriceForNetTarget(setup.side,entry,minNetPct,NetProfitPolicy.FEE_PER_SIDE_RATE,exitSlip)
            ?:return reject("minimum target cannot be priced")
        fun inside(p: Double)=if(setup.side=="LONG") p<=setup.objectivePrice else p>=setup.objectivePrice
        val raw=when { inside(stretch)->stretch; inside(floor)->floor; else->return reject("structural room cannot clear net target after costs") }
        val target=ExecutionEconomicsPolicy.roundPrice(raw,tickSize,setup.side=="LONG")
            ?:return reject("target tick rounding failed")
        if(!inside(target)) return reject("rounded target exceeds structural objective")
        val net=NetProfitPolicy.netReturnPct(setup.side,entry,target,NetProfitPolicy.FEE_PER_SIDE_RATE,exitSlip)
            ?:return reject("net target economics invalid")
        if(net+1e-9<minNetPct) return reject("net target below required floor")
        val rr=net/stopRisk
        if(!rr.isFinite() || rr<minNetRewardRisk) return reject("net reward/risk below required threshold")
        return ExecutablePlanDecision(ExecutableTradePlan(setup.side,entry,stop,target,spread,net,stopRisk,rr,setup.type),null)
    }
}
