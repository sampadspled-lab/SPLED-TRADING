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
    const val MAX_SPREAD_PCT = 0.08
    const val MIN_NET_PROFIT_PCT = 0.40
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

internal data class NextFiveMinutePlan(
    val side: String,
    val score: Double,
    val entry: Double,
    val target: Double,
    val stop: Double,
    val stopPct: Double,
    val pullbackEntry: Double,
    val confirmationPrice: Double,
    val rangeLow: Double,
    val rangeHigh: Double,
    val targetNetPct: Double,
    val expectedNetMovePct: Double,
    val spreadPct: Double,
    val reason: String
)

/** Deterministic technical-only 5-minute setup filter: 1m entry timing, completed 5m regime confirmation. */
internal object NextFiveMinuteIntelligence {
    private const val MAX_STOP_PCT = 0.65
    private const val MIN_STOP_PCT = 0.08
    private const val MIN_REWARD_RISK = 1.25

    fun analyze(
        oneMinute: List<OhlcCandle>,
        fiveMinute: List<OhlcCandle>,
        spreadPct: Double
    ): NextFiveMinutePlan? {
        if (oneMinute.size < 60 || fiveMinute.size < 30) return null
        val slipRate = NetProfitPolicy.effectiveSlippageRate(spreadPct) ?: return null
        if (!oneMinute.all(::validCandle) || !fiveMinute.all(::validCandle)) return null

        val closes1m = oneMinute.map { it.close }
        val closes5m = fiveMinute.map { it.close }
        val last = oneMinute.last()
        val entryMarket = last.close
        if (entryMarket <= 0.0) return null

        val ema1Fast = ema(closes1m.takeLast(60), 9)
        val ema1Slow = ema(closes1m.takeLast(60), 21)
        val ema5Fast = ema(closes5m.takeLast(50), 9)
        val ema5Slow = ema(closes5m.takeLast(50), 21)

        val rsi7Series = wilderRsi(closes1m, 7)
        val rsi14Series = wilderRsi(closes1m, 14)
        val rsi5Series = wilderRsi(closes5m, 14)
        val rsi7 = rsi7Series.last()
        val rsi14 = rsi14Series.last()
        val rsi5 = rsi5Series.last()
        val rsi7Slope = rsi7 - rsi7Series[rsi7Series.lastIndex - 3]
        val rsi14Slope = rsi14 - rsi14Series[rsi14Series.lastIndex - 3]
        val rsi5Slope = rsi5 - rsi5Series[rsi5Series.lastIndex - 2]

        val macd = macdHistogram(closes1m)
        val histogram = macd.first
        val previousHistogram = macd.second
        val bullishMacd = histogram > 0.0 && histogram >= previousHistogram
        val bearishMacd = histogram < 0.0 && histogram <= previousHistogram
        val vwap = rollingVwap(oneMinute.takeLast(20))
        val medianVolume = median(oneMinute.dropLast(1).takeLast(20).map { it.volume })
        if (medianVolume <= 0.0) return null
        val relativeVolume = last.volume / medianVolume

        val atr1m = atr(oneMinute, 14)
        val atr5m = atr(fiveMinute, 14)
        val atr1mPct = atr1m / entryMarket * 100.0
        val atr5mPct = atr5m / entryMarket * 100.0
        if (atr1mPct !in 0.025..0.75 || atr5mPct !in 0.10..2.50) return null
        if (!vwap.isFinite() || vwap <= 0.0 || relativeVolume < 1.20) return null

        val prior = oneMinute.dropLast(1).takeLast(5)
        val priorHigh = prior.maxOf { it.high }
        val priorLow = prior.minOf { it.low }
        val candleRange = (last.high - last.low).coerceAtLeast(1e-12)
        val bodyPct = abs(last.close - last.open) / candleRange
        val strongBullCandle = last.close > last.open &&
            (last.close - last.low) / candleRange >= 0.68 && bodyPct >= 0.30
        val strongBearCandle = last.close < last.open &&
            (last.high - last.close) / candleRange >= 0.68 && bodyPct >= 0.30
        val bullishStructure = strongBullCandle || last.close >= priorHigh * 0.9998
        val bearishStructure = strongBearCandle || last.close <= priorLow * 1.0002

        val bullishDivergence = hasBullishDivergence(oneMinute, rsi14Series)
        val bearishDivergence = hasBearishDivergence(oneMinute, rsi14Series)

        val longVotes = listOf(
            ema1Fast > ema1Slow,
            ema5Fast > ema5Slow,
            rsi7 in 50.0..74.0 && rsi7 >= rsi14 && rsi7Slope >= 0.25,
            rsi14 in 51.0..69.0 && rsi14Slope >= 0.15,
            rsi5 in 50.0..70.0 && rsi5Slope >= 0.0,
            bullishMacd,
            last.close > vwap,
            relativeVolume >= 1.20,
            bullishStructure
        ).count { it }
        val shortVotes = listOf(
            ema1Fast < ema1Slow,
            ema5Fast < ema5Slow,
            rsi7 in 26.0..50.0 && rsi7 <= rsi14 && rsi7Slope <= -0.25,
            rsi14 in 31.0..49.0 && rsi14Slope <= -0.15,
            rsi5 in 30.0..50.0 && rsi5Slope <= 0.0,
            bearishMacd,
            last.close < vwap,
            relativeVolume >= 1.20,
            bearishStructure
        ).count { it }

        val side = when {
            longVotes >= 7 && longVotes >= shortVotes + 3 &&
                ema1Fast > ema1Slow && ema5Fast > ema5Slow &&
                rsi14 > 50.0 && bullishMacd && !bearishDivergence -> "LONG"
            shortVotes >= 7 && shortVotes >= longVotes + 3 &&
                ema1Fast < ema1Slow && ema5Fast < ema5Slow &&
                rsi14 < 50.0 && bearishMacd && !bullishDivergence -> "SHORT"
            else -> return null
        }

        val votes = if (side == "LONG") longVotes else shortVotes
        val projectedGrossMovePct = max(atr1mPct * sqrt(5.0) * 1.60, atr5mPct * 0.75)
        val roundTripCostPct = NetProfitPolicy.estimatedRoundTripCostPct(spreadPct) ?: return null
        val expectedNetMovePct = projectedGrossMovePct - roundTripCostPct
        if (!expectedNetMovePct.isFinite() ||
            expectedNetMovePct + 1e-9 < NetProfitPolicy.MIN_NET_PROFIT_PCT
        ) return null

        val targetNetPct = if (expectedNetMovePct + 1e-9 >= NetProfitPolicy.STRETCH_NET_PROFIT_PCT)
            NetProfitPolicy.STRETCH_NET_PROFIT_PCT else NetProfitPolicy.MIN_NET_PROFIT_PCT
        val plannedEntryFill = if (side == "LONG") entryMarket * (1.0 + slipRate)
            else entryMarket * (1.0 - slipRate)
        val target = NetProfitPolicy.marketPriceForNetTarget(
            side, plannedEntryFill, targetNetPct, NetProfitPolicy.FEE_PER_SIDE_RATE, slipRate
        ) ?: return null

        val structuralStop = if (side == "LONG") {
            oneMinute.takeLast(8).minOf { it.low } - atr1m * 0.10
        } else {
            oneMinute.takeLast(8).maxOf { it.high } + atr1m * 0.10
        }
        val stopPct = abs(plannedEntryFill - structuralStop) / plannedEntryFill * 100.0
        if (!stopPct.isFinite() || stopPct !in MIN_STOP_PCT..MAX_STOP_PCT) return null
        val rewardPct = abs(target - plannedEntryFill) / plannedEntryFill * 100.0
        if (!rewardPct.isFinite() || rewardPct / stopPct < MIN_REWARD_RISK) return null

        val momentumBonus = min(5.0, max(0.0, (relativeVolume - 1.20) * 3.0))
        val divergenceBonus = if ((side == "LONG" && bullishDivergence) ||
            (side == "SHORT" && bearishDivergence)) 2.0 else 0.0
        val score = (48.0 + votes * 5.0 + momentumBonus + divergenceBonus).coerceIn(0.0, 99.0)
        if (score < 82.0) return null

        val pullback = if (side == "LONG") max(entryMarket - atr1m * 0.15, structuralStop + atr1m * 0.20)
            else min(entryMarket + atr1m * 0.15, structuralStop - atr1m * 0.20)
        val confirmation = if (side == "LONG") entryMarket + atr1m * 0.08
            else entryMarket - atr1m * 0.08
        val rangeMove = entryMarket * projectedGrossMovePct / 100.0
        val rsi7Text = "%.1f".format(rsi7)
        val rsi14Text = "%.1f".format(rsi14)
        val rsi5Text = "%.1f".format(rsi5)
        val slopeSign = if (rsi14Slope >= 0.0) "+" else ""
        val histogramSign = if (histogram >= 0.0) "+" else ""
        val reason = buildString {
            append("5m technical confluence · $votes/9 checks · Wilder RSI7 $rsi7Text / RSI14 $rsi14Text")
            append(" · RSI slope $slopeSign" + "%.2f".format(rsi14Slope))
            append(" · 5m RSI $rsi5Text")
            append(" · MACD histogram $histogramSign" + "%.5f".format(histogram))
            append(" · RVOL " + "%.2f".format(relativeVolume) + "x")
            append(" · spread " + "%.3f".format(spreadPct) + "%")
            if ((side == "LONG" && bullishDivergence) || (side == "SHORT" && bearishDivergence)) {
                append(" · confirming RSI divergence")
            }
            append(" · estimated net range " + "%.2f".format(expectedNetMovePct) + "%")
        }

        return NextFiveMinutePlan(
            side, score, entryMarket, target, structuralStop, stopPct,
            pullback, confirmation, entryMarket - rangeMove, entryMarket + rangeMove,
            targetNetPct, expectedNetMovePct, spreadPct, reason
        )
    }

    /** Wilder RSI aligned to input indices; warm-up positions are neutral 50s. */
    fun wilderRsi(values: List<Double>, period: Int): List<Double> {
        if (period <= 0 || values.size <= period) return List(values.size) { 50.0 }
        var avgGain = 0.0
        var avgLoss = 0.0
        for (i in 1..period) {
            val change = values[i] - values[i - 1]
            if (change > 0.0) avgGain += change else avgLoss -= change
        }
        avgGain /= period
        avgLoss /= period
        val result = MutableList(values.size) { 50.0 }
        result[period] = rsiFromAverages(avgGain, avgLoss)
        for (i in period + 1 until values.size) {
            val change = values[i] - values[i - 1]
            avgGain = (avgGain * (period - 1) + max(change, 0.0)) / period
            avgLoss = (avgLoss * (period - 1) + max(-change, 0.0)) / period
            result[i] = rsiFromAverages(avgGain, avgLoss)
        }
        return result
    }

    private fun rsiFromAverages(gain: Double, loss: Double): Double = when {
        loss <= 1e-12 && gain <= 1e-12 -> 50.0
        loss <= 1e-12 -> 100.0
        gain <= 1e-12 -> 0.0
        else -> 100.0 - 100.0 / (1.0 + gain / loss)
    }

    private fun validCandle(c: OhlcCandle): Boolean =
        c.open.isFinite() && c.high.isFinite() && c.low.isFinite() &&
            c.close.isFinite() && c.volume.isFinite() &&
            c.open > 0.0 && c.high >= max(c.open, c.close) &&
            c.low <= min(c.open, c.close) && c.low > 0.0 && c.volume >= 0.0

    private fun ema(values: List<Double>, period: Int): Double {
        if (values.size < period) return Double.NaN
        val multiplier = 2.0 / (period + 1.0)
        var value = values.take(period).average()
        for (i in period until values.size) value = values[i] * multiplier + value * (1.0 - multiplier)
        return value
    }

    private fun macdHistogram(values: List<Double>): Pair<Double, Double> {
        if (values.size < 40) return Double.NaN to Double.NaN
        val macdLine = mutableListOf<Double>()
        for (end in 26..values.size) {
            val window = values.take(end)
            macdLine += ema(window, 12) - ema(window, 26)
        }
        val signal = mutableListOf<Double>()
        val multiplier = 2.0 / 10.0
        var value = macdLine.take(9).average()
        signal += value
        for (i in 9 until macdLine.size) {
            value = macdLine[i] * multiplier + value * (1.0 - multiplier)
            signal += value
        }
        if (signal.size < 2) return Double.NaN to Double.NaN
        return (macdLine.last() - signal.last()) to
            (macdLine[macdLine.lastIndex - 1] - signal[signal.lastIndex - 1])
    }

    private fun atr(candles: List<OhlcCandle>, period: Int): Double {
        if (candles.size <= period) return Double.NaN
        val ranges = (candles.size - period until candles.size).map { i ->
            val current = candles[i]
            val previousClose = candles[i - 1].close
            max(current.high - current.low,
                max(abs(current.high - previousClose), abs(current.low - previousClose)))
        }
        return ranges.average()
    }

    private fun rollingVwap(candles: List<OhlcCandle>): Double {
        val totalVolume = candles.sumOf { it.volume }
        if (totalVolume <= 0.0) return Double.NaN
        return candles.sumOf { ((it.high + it.low + it.close) / 3.0) * it.volume } / totalVolume
    }

    private fun median(values: List<Double>): Double {
        val sorted = values.filter { it.isFinite() && it > 0.0 }.sorted()
        if (sorted.isEmpty()) return 0.0
        val middle = sorted.size / 2
        return if (sorted.size % 2 == 0) (sorted[middle - 1] + sorted[middle]) / 2.0
            else sorted[middle]
    }

    private fun hasBullishDivergence(candles: List<OhlcCandle>, rsi: List<Double>): Boolean {
        val pivots = (2 until candles.size - 2).filter { i ->
            i >= candles.size - 35 &&
                candles[i].low <= candles[i - 1].low && candles[i].low < candles[i + 1].low &&
                candles[i].low <= candles[i - 2].low && candles[i].low < candles[i + 2].low
        }.takeLast(2)
        if (pivots.size < 2) return false
        val previous = pivots.first()
        val latest = pivots.last()
        return candles[latest].low < candles[previous].low * 0.999 &&
            rsi[latest] > rsi[previous] + 2.0
    }

    private fun hasBearishDivergence(candles: List<OhlcCandle>, rsi: List<Double>): Boolean {
        val pivots = (2 until candles.size - 2).filter { i ->
            i >= candles.size - 35 &&
                candles[i].high >= candles[i - 1].high && candles[i].high > candles[i + 1].high &&
                candles[i].high >= candles[i - 2].high && candles[i].high > candles[i + 2].high
        }.takeLast(2)
        if (pivots.size < 2) return false
        val previous = pivots.first()
        val latest = pivots.last()
        return candles[latest].high > candles[previous].high * 1.001 &&
            rsi[latest] < rsi[previous] - 2.0
    }
}
