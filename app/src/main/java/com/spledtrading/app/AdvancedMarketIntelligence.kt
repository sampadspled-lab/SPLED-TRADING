package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.max

/** Aggregate notional in the first visible order-book levels. */
internal data class OrderBookNotional(
    val bidNotional: Double,
    val askNotional: Double
) {
    fun imbalance(): Double? {
        if (!bidNotional.isFinite() || !askNotional.isFinite() ||
            bidNotional < 0.0 || askNotional < 0.0
        ) return null
        val total = bidNotional + askNotional
        if (total <= 0.0) return null
        return ((bidNotional - askNotional) / total).takeIf { it.isFinite() }
    }
}

internal data class AdvancedContextAdjustment(
    val scoreAdjustment: Double,
    val summary: String,
    val directionConfirmed: Boolean,
    val directionReason: String,
    val supportingEvidence: List<String>,
    val opposingEvidence: List<String>
)

/**
 * Adds independent technical context to an already valid base-timeframe setup.
 *
 * Higher timeframes, structure, taker-flow delta, OI and depth are deliberately
 * soft inputs. Missing or conflicting context changes ranking only; it does not
 * suppress a candidate or relax the base execution/risk checks.
 */
internal object AdvancedMarketIntelligence {
    fun evaluate(
        side: String,
        baseTimeframeBars: List<OhlcCandle>,
        fifteenMinuteBars: List<OhlcCandle>,
        oneHourBars: List<OhlcCandle>,
        btcBaseTimeframeBars: List<OhlcCandle>,
        baseTimeframeMinutes: Int = 5,
        btcBaseTimeframeMinutes: Int = baseTimeframeMinutes,
        openInterestChangePct: Double? = null,
        orderBook: OrderBookNotional? = null,
        orderFlow: OrderFlowMetrics? = null,
        positioningSnapshot: FuturesPositioningSnapshot? = null,
        ethBaseTimeframeBars: List<OhlcCandle> = emptyList()
    ): AdvancedContextAdjustment {
        if (side != "LONG" && side != "SHORT") {
            return AdvancedContextAdjustment(
                0.0, "advanced context unavailable", false,
                "invalid trade side", emptyList(), emptyList()
            )
        }

        val direction = if (side == "LONG") 1.0 else -1.0
        var adjustment = 0.0
        val notes = mutableListOf<String>()
        val directionalEvidence = linkedMapOf<String, Boolean>()

        fun applyFrame(name: String, bars: List<OhlcCandle>, weight: Double) {
            val trend = trendDirection(bars)
            if (trend == 0) return
            val aligned = trend * direction > 0.0
            directionalEvidence[name] = aligned
            adjustment += if (aligned) weight else -weight
            notes += "$name ${if (aligned) "aligned" else "opposed"}"
        }
        applyFrame("15m", fifteenMinuteBars, 2.0)
        applyFrame("1h", oneHourBars, 1.0)

        val structure = structureEvent(baseTimeframeBars)
        if (structure.direction != 0) {
            val aligned = structure.direction * direction > 0.0
            directionalEvidence["structure"] = aligned
            adjustment += if (aligned) 2.0 else -2.0
            notes += "${if (aligned) "supportive" else "opposing"} ${structure.label}"
        }

        val cvd = listOf(5, 10, 20).map { window -> cvdDeltaRatio(baseTimeframeBars, window) }
        val availableCvd = cvd.filterNotNull()
        if (availableCvd.isNotEmpty()) {
            val alignedCount = availableCvd.count { it * direction >= 0.06 }
            val opposingCount = availableCvd.count { it * direction <= -0.06 }
            if (alignedCount >= 2) directionalEvidence["CVD"] = true
            else if (opposingCount >= 2) directionalEvidence["CVD"] = false
            adjustment += when {
                alignedCount >= 2 -> 2.0
                alignedCount == 1 && opposingCount == 0 -> 1.0
                opposingCount >= 2 -> -2.0
                opposingCount == 1 && alignedCount == 0 -> -1.0
                else -> 0.0
            }
            notes += "taker delta " + availableCvd.joinToString("/") { "%+.2f".format(it) }
        }

        val relativeStrength = if (baseTimeframeMinutes == btcBaseTimeframeMinutes)
            relativeStrengthPct(baseTimeframeBars, btcBaseTimeframeBars) else null
        if (relativeStrength != null) {
            val signedStrength = relativeStrength * direction
            if (signedStrength >= 0.03) {
                directionalEvidence["BTC relative strength"] = true
                adjustment += 1.0
                notes += "relative strength supportive"
            } else if (signedStrength <= -0.03) {
                directionalEvidence["BTC relative strength"] = false
                adjustment -= 1.0
                notes += "relative strength weak"
            }
        }

        if (openInterestChangePct != null && openInterestChangePct.isFinite()) {
            val signedMomentum = recentReturnPct(baseTimeframeBars, 6)?.times(direction)
            if (signedMomentum != null && abs(openInterestChangePct) >= 0.10) {
                val points = when {
                    openInterestChangePct >= 0.10 && signedMomentum >= 0.03 -> 2.0
                    openInterestChangePct >= 0.10 && signedMomentum <= -0.03 -> -2.0
                    openInterestChangePct <= -0.10 && signedMomentum >= 0.03 -> 1.0
                    openInterestChangePct <= -0.10 && signedMomentum <= -0.03 -> -1.0
                    else -> 0.0
                }
                adjustment += points
                notes += "OI ${if (openInterestChangePct >= 0.0) "+" else ""}${"%.2f".format(openInterestChangePct)}%"
            }
        }

        val bookImbalance = orderBook?.imbalance()
        if (bookImbalance != null) {
            val signedPressure = bookImbalance * direction
            when {
                signedPressure >= 0.12 -> {
                    directionalEvidence["order book"] = true
                    adjustment += 2.0
                    notes += "depth pressure supportive"
                }
                signedPressure <= -0.12 -> {
                    directionalEvidence["order book"] = false
                    adjustment -= 2.0
                    notes += "depth pressure opposing"
                }
                else -> notes += "depth balanced"
            }
        }

        // Tick-level flow is used only when the local futures book is synchronized and fresh.
        // Missing/stale flow is neutral; it never becomes an unconditional trade veto.
        val flowNowMs = BinanceServerClock.nowMs().takeIf { it > 0L } ?: System.currentTimeMillis()
        val flowIsFresh = orderFlow != null &&
            orderFlow.bookAgeMs in 0L..OrderFlowIntelligence.MAX_BOOK_AGE_MS &&
            flowNowMs - orderFlow.observedAtMs in 0L..3_000L
        if (flowIsFresh) {
            val flow = orderFlow!!
            val signedOfi = flow.orderFlowImbalance * direction
            when {
                signedOfi >= 0.20 -> {
                    adjustment += 1.5
                    notes += "live OFI supportive"
                }
                signedOfi <= -0.20 -> {
                    adjustment -= 1.5
                    notes += "live OFI opposing"
                }
                else -> notes += "live OFI neutral"
            }
            val signedAggressor = flow.signedTradePressure * direction
            if (signedOfi >= 0.20 && signedAggressor >= 0.25) {
                directionalEvidence["live order flow"] = true
            } else if (signedOfi <= -0.20 && signedAggressor <= -0.25) {
                directionalEvidence["live order flow"] = false
            }
            when {
                flow.tradeCount >= 3 && signedAggressor >= 0.25 -> {
                    adjustment += 1.0
                    notes += "aggressive flow aligned"
                }
                flow.tradeCount >= 3 && signedAggressor <= -0.25 -> {
                    adjustment -= 1.0
                    notes += "aggressive flow opposed"
                }
            }
            val signedMicroprice = flow.micropriceBiasPct * direction
            when {
                signedMicroprice >= 0.005 -> adjustment += 0.5
                signedMicroprice <= -0.005 -> adjustment -= 0.5
            }
            val alignedAbsorption =
                (direction > 0.0 && flow.potentialBuyAbsorption) ||
                (direction < 0.0 && flow.potentialSellAbsorption)
            val opposedAbsorption =
                (direction > 0.0 && flow.potentialSellAbsorption) ||
                (direction < 0.0 && flow.potentialBuyAbsorption)
            if (alignedAbsorption) {
                adjustment += 1.0
                notes += "potential absorption supports setup"
            } else if (opposedAbsorption) {
                adjustment -= 1.0
                notes += "potential absorption opposes setup"
            }
            notes += "live order flow trades · age ${flow.bookAgeMs}ms"
            if (flow.liquidationSnapshotCount > 0) {
                notes += "observed liquidation snapshots L=${"%.0f".format(flow.observedLongLiquidationNotional)} S=${"%.0f".format(flow.observedShortLiquidationNotional)}"
            }
        }

        // Futures positioning, broad market state and squeeze context are soft ranking inputs.
        val contextNowMs = BinanceServerClock.nowMs().takeIf { it > 0L } ?: System.currentTimeMillis()
        val positioning = FuturesPositioningIntelligence.evaluate(
            side, positioningSnapshot, contextNowMs, recentReturnPct(baseTimeframeBars, 6)
        )
        if (positioning.usableFields > 0) {
            adjustment += positioning.scoreAdjustment
            notes += positioning.summary
        }

        val regime = MarketRegimeClassifier.classify(baseTimeframeBars)
        when {
            regime.directionalBias * direction > 0.0 -> {
                directionalEvidence["local market regime"] = true
                adjustment += 0.50
            }
            regime.directionalBias * direction < 0.0 -> {
                directionalEvidence["local market regime"] = false
                adjustment -= 0.50
            }
            regime.regime == MarketRegime.HIGH_VOLATILITY -> adjustment -= 0.25
        }
        if (regime.regime != MarketRegime.UNKNOWN) notes += regime.summary

        val crossAsset = CrossAssetIntelligence.evaluate(
            side, baseTimeframeBars, btcBaseTimeframeBars, ethBaseTimeframeBars
        )
        if (crossAsset.btcReturnPct != null) {
            if (crossAsset.scoreAdjustment >= 1.0) directionalEvidence["cross-asset context"] = true
            else if (crossAsset.scoreAdjustment <= -1.0) directionalEvidence["cross-asset context"] = false
            adjustment += crossAsset.scoreAdjustment
            notes += crossAsset.summary
        }

        val squeeze = LiquidationSqueezeIntelligence.evaluate(side, orderFlow)
        if (squeeze.pressure != SqueezePressure.UNKNOWN) {
            adjustment += squeeze.scoreAdjustment
            notes += squeeze.summary
        }

        val summary = if (notes.isEmpty()) {
            "advanced context n/a · base setup retained"
        } else {
            "advanced: " + notes.joinToString(" · ")
        }
        val decision = DirectionConfirmationPolicy.evaluate(directionalEvidence)
        return AdvancedContextAdjustment(
            scoreAdjustment = adjustment.coerceIn(-6.0, 8.0),
            summary = summary,
            directionConfirmed = decision.accepted,
            directionReason = decision.rejectionReason,
            supportingEvidence = decision.supportingEvidence,
            opposingEvidence = decision.opposingEvidence
        )
    }

    private data class StructureEvent(val direction: Int, val label: String)

    private fun structureEvent(bars: List<OhlcCandle>): StructureEvent {
        if (bars.size < 15) return StructureEvent(0, "")
        val start = max(2, bars.size - 42)
        val end = bars.lastIndex - 2
        if (end < start) return StructureEvent(0, "")
        var swingHigh: Double? = null
        var swingLow: Double? = null
        for (i in start..end) {
            val current = bars[i]
            val highPivot = current.high >= bars[i - 1].high &&
                current.high > bars[i - 2].high &&
                current.high >= bars[i + 1].high &&
                current.high > bars[i + 2].high
            val lowPivot = current.low <= bars[i - 1].low &&
                current.low < bars[i - 2].low &&
                current.low <= bars[i + 1].low &&
                current.low < bars[i + 2].low
            if (highPivot) swingHigh = current.high
            if (lowPivot) swingLow = current.low
        }

        val last = bars.last()
        val low = swingLow
        val high = swingHigh
        if (low != null && last.low < low && last.close > low) {
            return StructureEvent(1, "bullish liquidity sweep")
        }
        if (high != null && last.high > high && last.close < high) {
            return StructureEvent(-1, "bearish liquidity sweep")
        }
        if (high != null && last.close > high) {
            return StructureEvent(1, "bullish BOS")
        }
        if (low != null && last.close < low) {
            return StructureEvent(-1, "bearish BOS")
        }
        return StructureEvent(0, "")
    }

    private fun trendDirection(bars: List<OhlcCandle>): Int {
        if (bars.size < 25) return 0
        val closes = bars.map { it.close }
        if (closes.any { !it.isFinite() || it <= 0.0 }) return 0
        val fast = ema(closes, 8)
        val slow = ema(closes, 21)
        val priorFast = ema(closes.dropLast(2), 8)
        val last = closes.last()
        return when {
            fast > slow && fast > priorFast && last >= fast -> 1
            fast < slow && fast < priorFast && last <= fast -> -1
            else -> 0
        }
    }

    private fun cvdDeltaRatio(bars: List<OhlcCandle>, window: Int): Double? {
        val complete = bars.takeLast(window).filter {
            it.volume.isFinite() && it.volume > 0.0 &&
                it.takerBuyVolume != null && it.takerBuyVolume.isFinite() &&
                it.takerBuyVolume >= 0.0 && it.takerBuyVolume <= it.volume * 1.001
        }
        if (complete.size < minOf(3, window)) return null
        val total = complete.sumOf { it.volume }
        if (total <= 0.0) return null
        val buy = complete.sumOf { it.takerBuyVolume ?: 0.0 }
        return ((2.0 * buy - total) / total).takeIf { it.isFinite() }
    }

    private fun relativeStrengthPct(
        coinBars: List<OhlcCandle>,
        btcBars: List<OhlcCandle>
    ): Double? {
        val coinTimed = coinBars.filter { it.closeTimeMs > 0L }
        val btcTimed = btcBars.filter { it.closeTimeMs > 0L }
        if (coinTimed.isNotEmpty() || btcTimed.isNotEmpty()) {
            val coinByClose = coinTimed.associateBy { it.closeTimeMs }
            val btcByClose = btcTimed.associateBy { it.closeTimeMs }
            val commonCloseTimes = coinByClose.keys.intersect(btcByClose.keys).sorted()
            if (commonCloseTimes.size < 7) return null
            val window = commonCloseTimes.takeLast(7)
            val first = window.first()
            val last = window.last()
            val coinStart = coinByClose[first]?.close ?: return null
            val coinEnd = coinByClose[last]?.close ?: return null
            val btcStart = btcByClose[first]?.close ?: return null
            val btcEnd = btcByClose[last]?.close ?: return null
            if (listOf(coinStart, coinEnd, btcStart, btcEnd).any { !it.isFinite() || it <= 0.0 }) return null
            val coinReturn = (coinEnd / coinStart - 1.0) * 100.0
            val btcReturn = (btcEnd / btcStart - 1.0) * 100.0
            return (coinReturn - btcReturn).takeIf { it.isFinite() }
        }
        // Synthetic unit-test bars have no exchange timestamps; keep a deterministic
        // fallback for those fixtures only. Live Binance candles always carry closeTimeMs.
        val coin = recentReturnPct(coinBars, 6) ?: return null
        val btc = recentReturnPct(btcBars, 6) ?: return null
        return (coin - btc).takeIf { it.isFinite() }
    }

    private fun recentReturnPct(bars: List<OhlcCandle>, periods: Int): Double? {
        if (bars.size <= periods) return null
        val previous = bars[bars.lastIndex - periods].close
        val current = bars.last().close
        if (!previous.isFinite() || !current.isFinite() || previous <= 0.0 || current <= 0.0) return null
        return ((current / previous - 1.0) * 100.0).takeIf { it.isFinite() }
    }

    private fun ema(values: List<Double>, period: Int): Double {
        if (values.size < period) return Double.NaN
        val multiplier = 2.0 / (period + 1.0)
        var result = values.take(period).average()
        for (i in period until values.size) {
            result = values[i] * multiplier + result * (1.0 - multiplier)
        }
        return result
    }
}
