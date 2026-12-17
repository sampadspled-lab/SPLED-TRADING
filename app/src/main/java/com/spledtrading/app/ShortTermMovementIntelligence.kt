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
    val reason: String,
    // Entry-time diagnostics retained for winner-vs-miss attribution. These are
    // descriptive inputs only; they do not change the trading decision.
    val atrPct: Double = Double.NaN,
    val rsi7: Double = Double.NaN,
    val directionalRsiSlope: Double = Double.NaN,
    val directionalMomentumPct: Double = Double.NaN,
    val directionalEmaSeparationPct: Double = Double.NaN,
    val relativeVolume: Double = Double.NaN,
    val candleBodyFraction: Double = Double.NaN,
    val directionalCloseLocation: Double = Double.NaN,
    val directionalVwapDistancePct: Double = Double.NaN,
    val adx: Double = Double.NaN,
    val directionalDiGap: Double = Double.NaN,
    val directionalTakerRatio: Double = Double.NaN,
    val atrExpansion: Double = Double.NaN,
    val emaStretchPct: Double = Double.NaN,
    val directionalBreakout: Boolean = false,
    val structuralRoomPct: Double = Double.NaN,
    val netRewardRisk: Double = Double.NaN,
    val directionalVotes: Int = 0
)

/**
 * Technical-only short-term movement intelligence.
 * Completed 3m bars are the data source, not a fixed forecast or holding-time horizon.
 */
internal object ShortTermMovementIntelligence {
    const val INPUT_INTERVAL = "3m"
    const val MIN_GROSS_MOVE_PCT = 0.30
    const val MAX_GROSS_TARGET_PCT = 0.45

    private const val MIN_STOP_PCT = 0.05
    private const val MAX_STOP_PCT = 0.80
    const val MIN_NET_REWARD_RISK = 1.0

    fun analyze(candles: List<OhlcCandle>, spreadPct: Double): ShortTermMovementPlan? {
        if (candles.size < 30 || !candles.all(::validCandle)) return null
        val exitSlippage = NetProfitPolicy.effectiveSlippageRate(spreadPct) ?: return null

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
        if (!atrPct.isFinite() || atrPct !in 0.015..5.0) return null
        val momentumThresholdPct = max(0.035, atrPct * 0.15)

        val priorBars = candles.dropLast(1).takeLast(6)
        val priorHigh = priorBars.maxOf { it.high }
        val priorLow = priorBars.minOf { it.low }
        val shortRangePct = (priorHigh - priorLow) / price * 100.0

        val currentBarRange = (last.high - last.low).coerceAtLeast(1e-12)
        val bodyFraction = abs(last.close - last.open) / currentBarRange
        val closeLocation = (last.close - last.low) / currentBarRange
        val bullishBar = last.close > last.open && bodyFraction >= 0.35 && closeLocation >= 0.62
        val bearishBar = last.close < last.open && bodyFraction >= 0.35 && closeLocation <= 0.38
        val bullishBreakout = last.close > priorHigh
        val bearishBreakout = last.close < priorLow
        val vwap = rollingVwap(candles.takeLast(12))

        // Six directional votes. Relative volume is activity confirmation, not a direction vote.
        val longVotes = listOf(
            emaFast > emaSlow,
            rsiNow in 45.0..82.0 && rsiSlope >= 0.0,
            momentumPct >= momentumThresholdPct,
            macdNow > 0.0 || macdNow >= macdBefore,
            bullishBar || bullishBreakout,
            price >= vwap
        ).count { it }
        val shortVotes = listOf(
            emaFast < emaSlow,
            rsiNow in 18.0..55.0 && rsiSlope <= 0.0,
            momentumPct <= -momentumThresholdPct,
            macdNow < 0.0 || macdNow <= macdBefore,
            bearishBar || bearishBreakout,
            price <= vwap
        ).count { it }

        // Evaluate every eligible side through the complete target/stop/cost pipeline.
        val longWrongWay = WrongWayTradeGuard.assess(candles, "LONG")
        val shortWrongWay = WrongWayTradeGuard.assess(candles, "SHORT")
        val dmi = directionalMovement(candles, 14)
        val takerBuyRatio = takerBuyRatio(candles.takeLast(5))
        val preferredSide = DirectionalSidePolicy.selectSide(
            longVotes, shortVotes, longWrongWay.accepted, shortWrongWay.accepted,
            dmi.adx, dmi.plusDi, dmi.minusDi, takerBuyRatio
        )
        val eligibleSides = DirectionalSidePolicy.eligibleSides(
            longVotes, shortVotes, longWrongWay.accepted, shortWrongWay.accepted,
            dmi.adx, dmi.plusDi, dmi.minusDi, takerBuyRatio
        ).sortedBy { if (it == preferredSide) 0 else 1 }
        if (eligibleSides.isEmpty()) return null

        val previousAtr = atr(candles.dropLast(5).takeLast(14))
        val recentAtrExpansion = if (previousAtr > 1e-12) recentAtr / previousAtr else 1.0
        val volatilityExpanding = recentAtrExpansion >= 1.12
        val emaStretchPct = abs(price - emaFast) / price * 100.0
        val maximumEmaStretchPct = max(0.12, atrPct * 1.5)
        if (!emaStretchPct.isFinite() || emaStretchPct > maximumEmaStretchPct) return null
        val grossCapacity = max(
            atrPct * 3.8,
            max(shortRangePct * 1.10, abs(momentumPct) * 1.80)
        )
        if (!grossCapacity.isFinite() || grossCapacity <= 0.0) return null

        val capacityTarget = min(grossCapacity * 0.55, MAX_GROSS_TARGET_PCT)
        val entrySlippageRate = NetProfitPolicy.BASE_SLIPPAGE_PER_SIDE_RATE + spreadPct / 200.0
        val sidePlans = mutableListOf<ShortTermMovementPlan>()

        for (side in eligibleSides) {
            val isLong = side == "LONG"
            val dmiAligned = dmi.adx >= 18.0 &&
                if (isLong) dmi.plusDi > dmi.minusDi else dmi.minusDi > dmi.plusDi
            val takerFlowAligned = takerBuyRatio?.let {
                if (isLong) it >= 0.53 else it <= 0.47
            } ?: false
            val breakoutConfirmed = if (isLong) bullishBreakout && relativeVolume >= 1.10
                else bearishBreakout && relativeVolume >= 1.10
            // A setup needs at least one independent direction check beyond the six
            // highly correlated price/oscillator votes. A high confluence score alone
            // is not enough to justify a scalp entry.
            if (!dmiAligned && !takerFlowAligned && !breakoutConfirmed) continue
            val extraConfluence = (if (dmiAligned) 5.0 else 0.0) +
                (if (takerFlowAligned) 4.0 else 0.0) +
                (if (volatilityExpanding) 3.0 else 0.0) +
                (if (breakoutConfirmed) 3.0 else 0.0)

            // Turn the required net return into a side-specific gross target floor.
            // Entry estimate includes half-spread plus base slippage; final quote is rechecked later.
            val estimatedEntryFill = if (isLong) price * (1.0 + entrySlippageRate)
                else price * (1.0 - entrySlippageRate)
            val requiredGrossForNet = NetProfitPolicy.grossMovePctForNetTarget(
                side = side,
                entryFillPrice = estimatedEntryFill,
                targetNetPct = NetProfitPolicy.MIN_ACTIONABLE_NET_TARGET_PCT,
                feeRate = NetProfitPolicy.FEE_PER_SIDE_RATE,
                exitSlippageRate = exitSlippage
            ) ?: continue
            val minimumTargetGrossPct = max(MIN_GROSS_MOVE_PCT, requiredGrossForNet)
            if (minimumTargetGrossPct > MAX_GROSS_TARGET_PCT ||
                capacityTarget + 1e-9 < minimumTargetGrossPct
            ) continue

            val nearbyStructureRoom = nearestSwingRoomPct(candles, side, price)
            val breakoutHasPressure = breakoutConfirmed && dmiAligned &&
                (takerFlowAligned || relativeVolume >= 1.20)
            if (nearbyStructureRoom != null &&
                nearbyStructureRoom < minimumTargetGrossPct + 0.025 && !breakoutHasPressure
            ) continue
            val structureLimitedTarget = if (nearbyStructureRoom != null &&
                nearbyStructureRoom >= minimumTargetGrossPct + 0.025
            ) nearbyStructureRoom - 0.025 else capacityTarget
            val targetGrossPct = min(capacityTarget, structureLimitedTarget)
            if (targetGrossPct + 1e-9 < minimumTargetGrossPct) continue

            val estimatedTarget = if (isLong) {
                estimatedEntryFill * (1.0 + targetGrossPct / 100.0)
            } else {
                estimatedEntryFill * (1.0 - targetGrossPct / 100.0)
            }
            val expectedNet = NetProfitPolicy.netReturnPct(
                side, estimatedEntryFill, estimatedTarget,
                NetProfitPolicy.FEE_PER_SIDE_RATE, exitSlippage
            ) ?: continue
            if (expectedNet + 1e-9 < NetProfitPolicy.MIN_ACTIONABLE_NET_TARGET_PCT) continue

            val target = if (isLong) price * (1.0 + targetGrossPct / 100.0)
                else price * (1.0 - targetGrossPct / 100.0)
            // Use the completed signal candle's actual invalidation extreme.
            // The ATR buffer is technical; wider recent-bar extremes were making
            // cost-inclusive RR fail even when the entry candle had a clear invalidation.
            val signalBar = candles.last()
            val structuralStop = if (isLong) {
                signalBar.low - recentAtr * 0.05
            } else {
                signalBar.high + recentAtr * 0.05
            }
            val stopPct = abs(price - structuralStop) / price * 100.0
            if (!stopPct.isFinite() || stopPct !in MIN_STOP_PCT..MAX_STOP_PCT) continue

            // Do not accept a structurally valid stop when the planned net reward
            // cannot at least cover the full cost-inclusive loss at that stop.
            // Keep the structural stop intact; reject weak geometry rather than
            // artificially tightening the stop and overstating the setup.
            val estimatedStopExit = if (isLong) {
                structuralStop * (1.0 - exitSlippage)
            } else {
                structuralStop * (1.0 + exitSlippage)
            }
            val grossStopLossPct = if (isLong) {
                (estimatedEntryFill - estimatedStopExit) / estimatedEntryFill * 100.0
            } else {
                (estimatedStopExit - estimatedEntryFill) / estimatedEntryFill * 100.0
            }
            val stopFeePct = (
                NetProfitPolicy.FEE_PER_SIDE_RATE +
                    (estimatedStopExit / estimatedEntryFill) * NetProfitPolicy.FEE_PER_SIDE_RATE
                ) * 100.0
            val netStopRiskPct = grossStopLossPct + stopFeePct
            val netRewardRisk = if (netStopRiskPct > 0.0) expectedNet / netStopRiskPct else 0.0
            if (!netStopRiskPct.isFinite() || netStopRiskPct <= 0.0 ||
                netRewardRisk + 1e-9 < MIN_NET_REWARD_RISK
            ) continue

            val baseVotes = if (isLong) longVotes else shortVotes
            val volumeAligned = relativeVolume >= 1.0 &&
                if (isLong) bullishBar || bullishBreakout else bearishBar || bearishBreakout
            val volumeBonus = if (volumeAligned) min(6.0, max(0.0, (relativeVolume - 1.0) * 3.0))
                else 0.0
            val riskReward = targetGrossPct / stopPct
            val riskRewardAdjustment = when {
                riskReward >= 1.0 -> 4.0
                riskReward >= 0.75 -> 1.0
                else -> -4.0
            }
            val score = (
                48.0 + baseVotes * 5.0 + volumeBonus + extraConfluence + riskRewardAdjustment
            ).coerceIn(0.0, 98.0)

            val flowText = takerBuyRatio?.let { " · taker buy %.0f%%".format(it * 100.0) }
                ?: " · taker flow n/a"
            val volumeText = if (volumeAligned) " · directional volume confirmed"
                else " · RVOL %.2fx (no directional vote)".format(relativeVolume)
            val reason = "ATR %.3f%% · RSI7 %.1f (slope %+.2f) · EMA8/21 · MACD".format(atrPct, rsiNow, rsiSlope) +
                " · directional votes $baseVotes/6" + volumeText +
                " · DMI ADX %.1f".format(dmi.adx) +
                (if (dmiAligned) " aligned" else " neutral") +
                flowText +
                " · ATR expansion %.2fx".format(recentAtrExpansion) +
                " · estimated movement capacity %.2f%%".format(grossCapacity) +
                " · EMA stretch %.3f%% / limit %.3f%%".format(emaStretchPct, maximumEmaStretchPct) +
                " · net reward/risk %.2f".format(netRewardRisk) +
                " · target %.2f%% gross / %.3f%% estimated net".format(targetGrossPct, expectedNet)

            val directionalSign = if (isLong) 1.0 else -1.0
            val directionalEmaSeparation = if (isLong) {
                (emaFast / emaSlow - 1.0) * 100.0
            } else {
                (emaSlow / emaFast - 1.0) * 100.0
            }
            val directionalVwapDistance = if (isLong) {
                (price / vwap - 1.0) * 100.0
            } else {
                (vwap / price - 1.0) * 100.0
            }
            val directionalFlow = takerBuyRatio?.let { if (isLong) it else 1.0 - it } ?: Double.NaN
            val directionalDi = if (isLong) dmi.plusDi - dmi.minusDi else dmi.minusDi - dmi.plusDi
            val directionalClose = if (isLong) closeLocation else 1.0 - closeLocation
            val directionalMomentum = directionalSign * momentumPct
            val directionalSlope = directionalSign * rsiSlope
            val directionalRoom = nearbyStructureRoom ?: Double.NaN

            sidePlans += ShortTermMovementPlan(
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
                reason = reason,
                atrPct = atrPct,
                rsi7 = rsiNow,
                directionalRsiSlope = directionalSlope,
                directionalMomentumPct = directionalMomentum,
                directionalEmaSeparationPct = directionalEmaSeparation,
                relativeVolume = relativeVolume,
                candleBodyFraction = bodyFraction,
                directionalCloseLocation = directionalClose,
                directionalVwapDistancePct = directionalVwapDistance,
                adx = dmi.adx,
                directionalDiGap = directionalDi,
                directionalTakerRatio = directionalFlow,
                atrExpansion = recentAtrExpansion,
                emaStretchPct = emaStretchPct,
                directionalBreakout = if (isLong) bullishBreakout else bearishBreakout,
                structuralRoomPct = directionalRoom,
                netRewardRisk = netRewardRisk,
                directionalVotes = baseVotes
            )
        }
        return selectBestQualified(sidePlans)
    }

    /** Final choice occurs only after each direction passes its side-specific plan checks. */
    internal fun selectBestQualified(
        plans: List<ShortTermMovementPlan>
    ): ShortTermMovementPlan? {
        val ranked = plans.sortedWith(
            compareByDescending<ShortTermMovementPlan> { it.score }
                .thenByDescending { it.expectedNetPct }
                .thenBy { it.stopPct }
        )
        if (ranked.isEmpty()) return null
        val runnerUp = ranked.getOrNull(1) ?: return ranked.first()
        return ranked.first().takeIf { it.score - runnerUp.score >= 3.0 }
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
