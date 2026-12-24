package com.spledtrading.app

/**
 * Deterministic first-pass risk screen for identifying weak/ambiguous signals.
 * It is not a probability model and does not prove that a setup will hit its stop.
 */
internal data class FalseSignalRiskAssessment(
    val score: Int,
    val level: String,
    val reasons: List<String>
) {
    val shouldBlockPaperEntry: Boolean get() = score >= 2
}

internal object FalseSignalGuard {
    const val ATR_HOT_PCT = 2.0
    const val VOLUME_SPIKE_RATIO = 5.0
    const val LONG_RSI_EXHAUSTION = 80.0
    const val SHORT_RSI_EXHAUSTION = 20.0

    fun assess(
        side: String,
        atrPct: Double,
        volumeRatio: Double,
        rsi: Double,
        btcTrend: String
    ): FalseSignalRiskAssessment {
        val normalizedSide = side.uppercase()
        val normalizedBtc = btcTrend.uppercase()
        val reasons = mutableListOf<String>()

        if (!atrPct.isFinite() || atrPct <= 0.0) {
            reasons += "ATR unavailable"
        } else if (atrPct > ATR_HOT_PCT) {
            reasons += "ATR above 2.0%: high volatility / ambiguous 15m touches"
        }

        if (!volumeRatio.isFinite() || volumeRatio <= 0.0) {
            reasons += "Volume ratio unavailable"
        } else if (volumeRatio > VOLUME_SPIKE_RATIO) {
            reasons += "Volume above 5.0x: abnormal spike / exhaustion risk"
        }

        if (rsi.isFinite()) {
            if (normalizedSide == "LONG" && rsi > LONG_RSI_EXHAUSTION) {
                reasons += "LONG RSI above 80: momentum may be overextended"
            } else if (normalizedSide == "SHORT" && rsi < SHORT_RSI_EXHAUSTION) {
                reasons += "SHORT RSI below 20: downside may be exhausted"
            }
        } else {
            reasons += "RSI unavailable"
        }

        val btcCounterTrend =
            (normalizedSide == "LONG" && normalizedBtc == "BEAR") ||
            (normalizedSide == "SHORT" && normalizedBtc == "BULL")
        if (btcCounterTrend) {
            reasons += "Signal opposes BTC 1h regime"
        }

        // Missing data is reported, but does not silently add a risk point.
        val riskPoints = reasons.count {
            it.startsWith("ATR above") ||
                it.startsWith("Volume above") ||
                it.startsWith("LONG RSI") ||
                it.startsWith("SHORT RSI") ||
                it.startsWith("Signal opposes")
        }
        val level = when {
            riskPoints >= 2 -> "HIGH"
            riskPoints == 1 -> "WATCH"
            else -> "LOW"
        }
        return FalseSignalRiskAssessment(riskPoints, level, reasons)
    }
}
