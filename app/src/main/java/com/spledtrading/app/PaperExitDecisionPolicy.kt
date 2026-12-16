package com.spledtrading.app

/** Deterministic paper exit trigger based on the exchange mark price. */
internal enum class PaperExitTrigger {
    STRUCTURAL_STOP,
    PRICE_TARGET
}

internal object PaperExitDecisionPolicy {
    fun decide(
        side: String,
        markPrice: Double,
        structuralStop: Double,
        plannedTarget: Double
    ): PaperExitTrigger? {
        if (side != "LONG" && side != "SHORT") return null
        if (listOf(markPrice, structuralStop, plannedTarget).any {
                !it.isFinite() || it <= 0.0
            }
        ) return null
        if (if (side == "LONG") structuralStop >= plannedTarget else structuralStop <= plannedTarget) return null

        return when (side) {
            "LONG" -> when {
                markPrice <= structuralStop -> PaperExitTrigger.STRUCTURAL_STOP
                markPrice >= plannedTarget -> PaperExitTrigger.PRICE_TARGET
                else -> null
            }
            "SHORT" -> when {
                markPrice >= structuralStop -> PaperExitTrigger.STRUCTURAL_STOP
                markPrice <= plannedTarget -> PaperExitTrigger.PRICE_TARGET
                else -> null
            }
            else -> null
        }
    }
}
