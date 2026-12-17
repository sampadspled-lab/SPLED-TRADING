package com.spledtrading.app

/** BTC market-regime ranking modifier shared by live scanning and historical replay. */
internal object BtcMarketRegimePolicy {
    fun regime(closedBars: List<OhlcCandle>): String {
        if (closedBars.size < 30) return "UNKNOWN"
        val closes = closedBars.map { it.close }
        if (closes.any { !it.isFinite() || it <= 0.0 }) return "UNKNOWN"
        val fast = ema(closes, 8)
        val slow = ema(closes, 21)
        return when {
            fast > slow * 1.0002 -> "BULL"
            fast < slow * 0.9998 -> "BEAR"
            else -> "SIDEWAYS"
        }
    }

    /** Original BTC overlay: +2 for tailwind, -3 for headwind, zero otherwise. */
    fun scoreAdjustment(side: String, regime: String): Double = when {
        side == "LONG" && regime == "BULL" -> 2.0
        side == "SHORT" && regime == "BEAR" -> 2.0
        side == "LONG" && regime == "BEAR" -> -3.0
        side == "SHORT" && regime == "BULL" -> -3.0
        else -> 0.0
    }

    /** Directional regime label for feature attribution. */
    fun directionalAlignment(side: String, regime: String): Double =
        when {
            side != "LONG" && side != "SHORT" -> 0.0
            scoreAdjustment(side, regime) > 0.0 -> 1.0
            scoreAdjustment(side, regime) < 0.0 -> -1.0
            else -> 0.0
        }

    private fun ema(values: List<Double>, period: Int): Double {
        if (values.size < period) return Double.NaN
        val multiplier = 2.0 / (period + 1.0)
        var result = values.take(period).average()
        for (index in period until values.size) {
            result = values[index] * multiplier + result * (1.0 - multiplier)
        }
        return result
    }
}
