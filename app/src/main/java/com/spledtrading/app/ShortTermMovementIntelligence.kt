package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

internal data class ShortTermMovementPlan(
    val side: String,
    val score: Double,
    val entry: Double,
    val target: Double,
    val stop: Double,
    val stopPct: Double,
    val targetGrossPct: Double,
    val expectedGrossMovePct: Double,
    val expectedNetPct: Double,
    val spreadPct: Double,
    val expectedMovePerMinutePct: Double,
    val estimatedMinutesToTarget: Double,
    val speedLabel: String,
    val reason: String,
    val setupType: PriceSetupType = PriceSetupType.MOMENTUM_CONTINUATION
)

/**
 * Technical-only short-term movement intelligence.
 * Completed 5m bars are the data source, not a fixed forecast or holding-time horizon.
 */
internal object ShortTermMovementIntelligence {
    const val INPUT_INTERVAL = "5m"
    const val MIN_GROSS_MOVE_PCT = 0.40
    const val MAX_GROSS_TARGET_PCT = 1.20
    const val MIN_DIRECTIONAL_IMPULSE_PCT = 0.10

    private const val MIN_STOP_PCT = 0.05
    private const val MAX_STOP_PCT = 0.80
    private const val FIVE_MINUTE_MIN_DIRECTIONAL_VOTES = 4
    private const val FIVE_MINUTE_DIRECTIONAL_VOTE_MARGIN = 2
    private const val ONE_MINUTE_MIN_DIRECTIONAL_VOTES = 4
    private const val ONE_MINUTE_DIRECTIONAL_VOTE_MARGIN = 1

    fun analyze(
        candles: List<OhlcCandle>,
        spreadPct: Double,
        timeframeMinutes: Int = 5,
        onReject: (String) -> Unit = {},
        orderFlow: OrderFlowMetrics? = null
    ): ShortTermMovementPlan? {
        fun reject(reason: String): ShortTermMovementPlan? {
            onReject(reason)
            return null
        }
        if (timeframeMinutes != 1 && timeframeMinutes != 5) return reject("unsupported timeframe")
        if (candles.size < 30) return reject("fewer than 30 completed candles")
        if (!candles.all(::validCandle)) return reject("invalid OHLCV candle data")
        val exitSlippage = NetProfitPolicy.effectiveSlippageRate(spreadPct) ?: return reject("spread exceeds executable limit or is missing")

        val closes = candles.map { it.close }
        val last = candles.last()
        val price = last.close
        val emaFast = ema(closes, 8)
        val emaSlow = ema(closes, 21)
        val rsiNow = rsi(closes, 7)
        val rsiSlope = rsiNow - rsi(closes.dropLast(2), 7)
        val macdNow = ema(closes, 8) - ema(closes, 21)
        val macdBefore = ema(closes.dropLast(2), 8) - ema(closes.dropLast(2), 21)
        val momentumPct = (price / closes[closes.lastIndex - 3] - 1.0) * 100.0

        val volumeBase = median(candles.dropLast(1).takeLast(20).map { it.volume })
        val relativeVolume = if (volumeBase > 0.0) last.volume / volumeBase else 1.0
        val recentAtr = atr(candles.takeLast(15))
        val atrPct = recentAtr / price * 100.0
        if (!atrPct.isFinite() || atrPct !in 0.015..5.0) return reject("ATR outside tradable volatility band")

        val rangeLookback = if (timeframeMinutes == 1) 12 else 8
        val priorBars = candles.dropLast(1).takeLast(rangeLookback)
        val priorHigh = priorBars.maxOf { it.high }
        val priorLow = priorBars.minOf { it.low }
        val shortRangePct = (priorHigh - priorLow) / price * 100.0

        val currentBarRange = (last.high - last.low).coerceAtLeast(1e-12)
        val bodyFraction = abs(last.close - last.open) / currentBarRange
        val closeLocation = (last.close - last.low) / currentBarRange
        val bullishBar = last.close > last.open && bodyFraction >= 0.25 && closeLocation >= 0.58
        val bearishBar = last.close < last.open && bodyFraction >= 0.25 && closeLocation <= 0.42
        val bullishBreakout = last.close > priorHigh
        val bearishBreakout = last.close < priorLow
        val vwap = rollingVwap(candles.takeLast(12))

        // Keep the original seven directional votes intact.
        val longVotes = listOf(
            emaFast > emaSlow,
            rsiNow in 45.0..88.0 && rsiSlope >= -0.10,
            momentumPct > 0.005,
            macdNow > 0.0 || macdNow >= macdBefore,
            relativeVolume >= 0.90,
            bullishBar || bullishBreakout,
            price >= vwap
        ).count { it }
        val shortVotes = listOf(
            emaFast < emaSlow,
            rsiNow in 12.0..55.0 && rsiSlope <= 0.10,
            momentumPct < -0.005,
            macdNow < 0.0 || macdNow <= macdBefore,
            relativeVolume >= 0.90,
            bearishBar || bearishBreakout,
            price <= vwap
        ).count { it }

        val side = selectDirection(longVotes, shortVotes, timeframeMinutes)
            ?: return reject(
                if (timeframeMinutes == 1)
                    "1m directional confluence below 4/7 or vote margin below 1"
                else "5m directional confluence below 5/7 or LONG/SHORT vote margin below 2"
            )
        val isLong = side == "LONG"
        val directionalImpulsePct = (last.close / last.open - 1.0) * 100.0
        if (!directionalImpulsePct.isFinite()) return reject("invalid latest-candle impulse")
        // Do not demand a single unusually large candle. A controlled continuation
        // across the last three completed bars is also valid when the close confirms it.
        val requiredImpulsePct = if (timeframeMinutes == 1) max(0.04, atrPct * 0.18)
            else max(MIN_DIRECTIONAL_IMPULSE_PCT, atrPct * 0.22)
        val lastBarConfirms = if (isLong) directionalImpulsePct >= requiredImpulsePct * 0.55
            else directionalImpulsePct <= -requiredImpulsePct * 0.55
        val recentMoveConfirms = if (isLong) {
            momentumPct >= requiredImpulsePct * 1.25 && closeLocation >= 0.54 &&
                (emaFast >= emaSlow || bullishBreakout)
        } else {
            momentumPct <= -requiredImpulsePct * 1.25 && closeLocation <= 0.46 &&
                (emaFast <= emaSlow || bearishBreakout)
        }
        if (!lastBarConfirms && !recentMoveConfirms) {
            return reject("no fresh directional impulse across last bar or three-bar pressure")
        }
        val wrongWay = WrongWayTradeGuard.assess(candles, side)
        if (!wrongWay.accepted) return reject("wrong-way guard: ${wrongWay.reason}")
        val structureSetup = PriceStructureSetupEngine.detect(candles, side, orderFlow).firstOrNull()

        // Additional, mostly-soft confirmations: trend strength, order-flow proxy and
        // expanding volatility. None are mandatory when the exchange kline omits flow data.
        val dmi = directionalMovement(candles, 14)
        val dmiAligned = dmi.adx >= 18.0 &&
            if (isLong) dmi.plusDi > dmi.minusDi else dmi.minusDi > dmi.plusDi
        val takerBuyRatio = takerBuyRatio(candles.takeLast(5))
        val takerFlowAligned = takerBuyRatio?.let {
            if (isLong) it >= 0.53 else it <= 0.47
        } ?: false
        val previousAtr = atr(candles.dropLast(5).takeLast(14))
        val recentAtrExpansion = if (previousAtr > 1e-12) recentAtr / previousAtr else 1.0
        val volatilityExpanding = recentAtrExpansion >= 1.12
        val breakoutConfirmed = if (isLong) bullishBreakout && relativeVolume >= 1.10
            else bearishBreakout && relativeVolume >= 1.10

        if (timeframeMinutes == 5 &&
            !hasIndependentDirectionalConfirmation(dmiAligned, takerFlowAligned, breakoutConfirmed)
        ) return reject("5m setup lacks independent DMI, taker-flow or volume-breakout confirmation")

        val extraConfluence = (if (dmiAligned) 5.0 else 0.0) +
            (if (takerFlowAligned) 4.0 else 0.0) +
            (if (volatilityExpanding) 3.0 else 0.0) +
            (if (breakoutConfirmed) 3.0 else 0.0)

        // Movement capacity is a capped recent-volatility proxy, never a probability claim.
        val grossCapacity = max(
            atrPct * 3.8,
            max(shortRangePct * 1.10, abs(momentumPct) * 1.80)
        )
        if (!grossCapacity.isFinite() || grossCapacity < MIN_GROSS_MOVE_PCT) return reject("insufficient measured movement capacity")

        // Estimate the furthest plausible gross move, then convert the selected net target
        // back into a market price after both-side fees and estimated exit slippage.
        // Use more of measured recent movement capacity; opposing-swing room,
        // net-fee target and final executable R:R checks remain hard constraints.
        val capacityTarget = min(grossCapacity * 0.78, MAX_GROSS_TARGET_PCT)
        val nearbySwingRoom = nearestSwingRoomPct(candles, side, price)
        val setupObjectiveRoom = structureSetup?.objectivePrice?.let { objective ->
            if (isLong && objective > price) (objective / price - 1.0) * 100.0
            else if (!isLong && objective < price) (1.0 - objective / price) * 100.0
            else null
        }
        val nearbyStructureRoom = listOfNotNull(nearbySwingRoom, setupObjectiveRoom).minOrNull()
        val breakoutHasPressure = breakoutConfirmed && dmiAligned &&
            (takerFlowAligned || relativeVolume >= 1.20)
        if (nearbyStructureRoom != null &&
            nearbyStructureRoom < MIN_GROSS_MOVE_PCT + 0.025 && !breakoutHasPressure
        ) return reject("opposing structure too close for net target")
        val structureLimitedTarget = if (nearbyStructureRoom != null)
            nearbyStructureRoom - 0.025 else capacityTarget
        val maxGrossTargetPct = min(capacityTarget, structureLimitedTarget)
        if (!maxGrossTargetPct.isFinite() || maxGrossTargetPct < MIN_GROSS_MOVE_PCT) return reject("structural room below minimum target")

        val maxReachPrice = if (isLong) price * (1.0 + maxGrossTargetPct / 100.0)
            else price * (1.0 - maxGrossTargetPct / 100.0)
        val maxReachNetPct = NetProfitPolicy.netReturnPct(
            side, price, maxReachPrice, NetProfitPolicy.FEE_PER_SIDE_RATE, exitSlippage
        ) ?: return reject("cannot price a net target")
        if (maxReachNetPct < NetProfitPolicy.ABSOLUTE_MIN_NET_PROFIT_PCT) return reject("movement capacity cannot clear absolute net fees/slippage floor")

        // Enforce at least 0.40% net after fees and estimated slippage; reject insufficient structure.
        // Extend up to 0.70% only when the measured movement envelope supports it.
        val expectedNet = min(NetProfitPolicy.STRETCH_NET_PROFIT_PCT, maxReachNetPct)
        if (expectedNet < NetProfitPolicy.ABSOLUTE_MIN_NET_PROFIT_PCT) return reject("expected net return below absolute minimum")
        val target = NetProfitPolicy.marketPriceForNetTarget(
            side, price, expectedNet, NetProfitPolicy.FEE_PER_SIDE_RATE, exitSlippage
        ) ?: return reject("net target price calculation failed")
        val targetGrossPct = abs(target / price - 1.0) * 100.0
        if (!targetGrossPct.isFinite() || targetGrossPct > maxGrossTargetPct + 1e-6) return reject("net target exceeds structural room")
        val timeEstimate = OpportunityRankingPolicy.estimateTimeToTarget(
            targetGrossPct, atrPct, momentumPct, timeframeMinutes
        ) ?: return reject("time-to-target estimate unavailable")

        val stopBars = candles.takeLast(4)
        val fallbackStructuralStop = if (isLong) {
            stopBars.minOf { it.low } - recentAtr * 0.05
        } else {
            stopBars.maxOf { it.high } + recentAtr * 0.05
        }
        val structuralStop = structureSetup?.invalidationPrice?.takeIf { candidate ->
            val distance = abs(price - candidate) / price * 100.0
            (if (isLong) candidate < price else candidate > price) && distance in MIN_STOP_PCT..MAX_STOP_PCT
        } ?: fallbackStructuralStop
        val stopPct = abs(price - structuralStop) / price * 100.0
        if (!stopPct.isFinite() || stopPct !in MIN_STOP_PCT..MAX_STOP_PCT) return reject("structural stop outside allowed risk band")

        val baseVotes = if (isLong) longVotes else shortVotes
        val volumeBonus = min(6.0, max(0.0, (relativeVolume - 1.0) * 3.0))
        val riskReward = targetGrossPct / stopPct
        val riskRewardAdjustment = when {
            riskReward >= 1.0 -> 4.0
            riskReward >= 0.75 -> 1.0
            else -> -4.0
        }
        val setupBonus = if (structureSetup != null) 2.0 else 0.0
        val score = (
            48.0 + baseVotes * 5.0 + volumeBonus + extraConfluence + riskRewardAdjustment + setupBonus
        ).coerceIn(0.0, 98.0)

        val flowText = takerBuyRatio?.let { " · taker buy %.0f%%".format(it * 100.0) }
            ?: " · taker flow n/a"
        val reason = "ATR %.3f%% · RSI7 %.1f (slope %+.2f) · EMA8/21 · MACD".format(atrPct, rsiNow, rsiSlope) +
            " · ${timeframeMinutes}m impulse %+.2f%% · base votes $baseVotes/7 · DMI ADX %.1f".format(directionalImpulsePct, dmi.adx) +
            (if (dmiAligned) " aligned" else " neutral") +
            flowText +
            " · RVOL %.2fx".format(relativeVolume) +
            " · ATR expansion %.2fx".format(recentAtrExpansion) +
            " · setup ${structureSetup?.type?.name ?: PriceSetupType.MOMENTUM_CONTINUATION.name}" +
            (structureSetup?.let { " · ${it.rationale}" } ?: " · generic momentum structure") +
            " · estimated movement capacity %.2f%%".format(grossCapacity) +
            " · target %.2f%% gross / %.3f%% net · estimated target time %.1f min".format(targetGrossPct, expectedNet, timeEstimate.estimatedMinutesToTarget)

        return ShortTermMovementPlan(
            side = side,
            score = score,
            entry = price,
            target = target,
            stop = structuralStop,
            stopPct = stopPct,
            targetGrossPct = targetGrossPct,
            expectedGrossMovePct = grossCapacity,
            expectedNetPct = expectedNet,
            spreadPct = spreadPct,
            expectedMovePerMinutePct = timeEstimate.expectedMovePerMinutePct,
            estimatedMinutesToTarget = timeEstimate.estimatedMinutesToTarget,
            speedLabel = timeEstimate.speedLabel,
            reason = reason,
            setupType = structureSetup?.type ?: PriceSetupType.MOMENTUM_CONTINUATION
        )
    }

    internal fun hasIndependentDirectionalConfirmation(
        dmiAligned: Boolean,
        takerFlowAligned: Boolean,
        breakoutConfirmed: Boolean
    ): Boolean = dmiAligned || takerFlowAligned || breakoutConfirmed

    /** One-minute votes are accepted only with completed 5m trend alignment; the primary 5m path keeps the stronger consensus floor. */
    internal fun selectDirection(
        longVotes: Int,
        shortVotes: Int,
        timeframeMinutes: Int = 5
    ): String? {
        if (longVotes !in 0..7 || shortVotes !in 0..7) return null
        val minimumVotes = when (timeframeMinutes) {
            1 -> ONE_MINUTE_MIN_DIRECTIONAL_VOTES
            5 -> FIVE_MINUTE_MIN_DIRECTIONAL_VOTES
            else -> return null
        }
        val requiredMargin = if (timeframeMinutes == 1)
            ONE_MINUTE_DIRECTIONAL_VOTE_MARGIN else FIVE_MINUTE_DIRECTIONAL_VOTE_MARGIN
        return when {
            longVotes >= minimumVotes &&
                longVotes >= shortVotes + requiredMargin -> "LONG"
            shortVotes >= minimumVotes &&
                shortVotes >= longVotes + requiredMargin -> "SHORT"
            else -> null
        }
    }

    private data class DmiResult(val adx: Double, val plusDi: Double, val minusDi: Double)

    /** Wilder-smoothed Directional Movement Index (DMI/ADX). */
    private fun directionalMovement(bars: List<OhlcCandle>, period: Int): DmiResult {
        if (bars.size <= period * 2) return DmiResult(0.0, 0.0, 0.0)
        val trueRanges = mutableListOf<Double>()
        val plusMoves = mutableListOf<Double>()
        val minusMoves = mutableListOf<Double>()
        for (i in 1 until bars.size) {
            val current = bars[i]
            val previous = bars[i - 1]
            val upMove = current.high - previous.high
            val downMove = previous.low - current.low
            trueRanges += max(
                current.high - current.low,
                max(abs(current.high - previous.close), abs(current.low - previous.close))
            )
            plusMoves += if (upMove > downMove && upMove > 0.0) upMove else 0.0
            minusMoves += if (downMove > upMove && downMove > 0.0) downMove else 0.0
        }

        var smoothTr = trueRanges.take(period).sum()
        var smoothPlus = plusMoves.take(period).sum()
        var smoothMinus = minusMoves.take(period).sum()
        val dxValues = mutableListOf<Double>()

        fun appendDx() {
            if (smoothTr <= 1e-12) {
                dxValues += 0.0
            } else {
                val plusDi = smoothPlus / smoothTr * 100.0
                val minusDi = smoothMinus / smoothTr * 100.0
                val total = plusDi + minusDi
                dxValues += if (total > 1e-12) abs(plusDi - minusDi) / total * 100.0 else 0.0
            }
        }

        appendDx()
        for (i in period until trueRanges.size) {
            smoothTr = smoothTr - smoothTr / period + trueRanges[i]
            smoothPlus = smoothPlus - smoothPlus / period + plusMoves[i]
            smoothMinus = smoothMinus - smoothMinus / period + minusMoves[i]
            appendDx()
        }
        if (dxValues.size < period) return DmiResult(0.0, 0.0, 0.0)
        var adx = dxValues.take(period).average()
        for (i in period until dxValues.size) {
            adx = (adx * (period - 1) + dxValues[i]) / period
        }
        val finalPlusDi = if (smoothTr > 1e-12) smoothPlus / smoothTr * 100.0 else 0.0
        val finalMinusDi = if (smoothTr > 1e-12) smoothMinus / smoothTr * 100.0 else 0.0
        return DmiResult(adx, finalPlusDi, finalMinusDi)
    }

    private fun takerBuyRatio(bars: List<OhlcCandle>): Double? {
        val complete = bars.filter { candle ->
            candle.takerBuyVolume != null && candle.takerBuyVolume.isFinite() &&
                candle.takerBuyVolume >= 0.0 && candle.volume > 0.0
        }
        if (complete.isEmpty()) return null
        val totalVolume = complete.sumOf { it.volume }
        if (totalVolume <= 0.0) return null
        val buyVolume = complete.sumOf { it.takerBuyVolume ?: 0.0 }
        return (buyVolume / totalVolume).takeIf { it.isFinite() && it in 0.0..1.0 }
    }

    private fun nearestSwingRoomPct(
        bars: List<OhlcCandle>,
        side: String,
        entry: Double
    ): Double? {
        val start = max(2, bars.size - 40)
        val end = bars.lastIndex - 2
        if (end < start) return null
        val distances = mutableListOf<Double>()
        for (i in start..end) {
            val current = bars[i]
            if (side == "LONG") {
                val isSwingHigh = current.high >= bars[i - 1].high &&
                    current.high > bars[i - 2].high &&
                    current.high >= bars[i + 1].high &&
                    current.high > bars[i + 2].high
                val distance = (current.high / entry - 1.0) * 100.0
                if (isSwingHigh && distance > 0.02) distances += distance
            } else {
                val isSwingLow = current.low <= bars[i - 1].low &&
                    current.low < bars[i - 2].low &&
                    current.low <= bars[i + 1].low &&
                    current.low < bars[i + 2].low
                val distance = (1.0 - current.low / entry) * 100.0
                if (isSwingLow && distance > 0.02) distances += distance
            }
        }
        return distances.minOrNull()
    }

    private fun validCandle(c: OhlcCandle): Boolean =
        c.open.isFinite() && c.high.isFinite() && c.low.isFinite() && c.close.isFinite() &&
            c.volume.isFinite() && c.open > 0.0 && c.low > 0.0 &&
            c.high >= max(c.open, c.close) && c.low <= min(c.open, c.close) &&
            c.volume >= 0.0 && (c.takerBuyVolume == null ||
            (c.takerBuyVolume.isFinite() && c.takerBuyVolume >= 0.0 && c.takerBuyVolume <= c.volume * 1.001))

    private fun ema(v: List<Double>, p: Int): Double {
        if (v.size < p) return Double.NaN
        val k = 2.0 / (p + 1.0)
        var e = v.take(p).average()
        for (i in p until v.size) e = v[i] * k + e * (1.0 - k)
        return e
    }

    private fun rsi(v: List<Double>, p: Int): Double {
        if (v.size <= p) return 50.0
        var gain = 0.0
        var loss = 0.0
        for (i in 1..p) {
            val d = v[i] - v[i - 1]
            if (d > 0.0) gain += d else loss -= d
        }
        gain /= p
        loss /= p
        for (i in p + 1 until v.size) {
            val d = v[i] - v[i - 1]
            gain = (gain * (p - 1) + max(d, 0.0)) / p
            loss = (loss * (p - 1) + max(-d, 0.0)) / p
        }
        return when {
            loss <= 1e-12 && gain <= 1e-12 -> 50.0
            loss <= 1e-12 -> 100.0
            gain <= 1e-12 -> 0.0
            else -> 100.0 - 100.0 / (1.0 + gain / loss)
        }
    }

    private fun atr(v: List<OhlcCandle>): Double {
        if (v.size < 2) return 0.0
        return v.drop(1).mapIndexed { index, candle ->
            val previousClose = v[index].close
            max(candle.high - candle.low,
                max(abs(candle.high - previousClose), abs(candle.low - previousClose)))
        }.average()
    }

    private fun rollingVwap(v: List<OhlcCandle>): Double {
        val volume = v.sumOf { it.volume }
        if (volume <= 0.0) return v.map { it.close }.average()
        return v.sumOf { ((it.high + it.low + it.close) / 3.0) * it.volume } / volume
    }

    private fun median(v: List<Double>): Double {
        val a = v.filter { it.isFinite() && it > 0.0 }.sorted()
        if (a.isEmpty()) return 0.0
        val m = a.size / 2
        return if (a.size % 2 == 0) (a[m - 1] + a[m]) / 2.0 else a[m]
    }
}
