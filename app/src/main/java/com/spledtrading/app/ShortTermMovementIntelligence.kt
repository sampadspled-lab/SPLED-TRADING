package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

internal data class ShortTermMovementPlan(
    val side: String, val score: Double, val entry: Double, val target: Double,
    val stop: Double, val stopPct: Double, val pullback: Double, val confirmation: Double,
    val rangeLow: Double, val rangeHigh: Double, val expectedGrossMovePct: Double,
    val expectedNetPct: Double, val spreadPct: Double, val reason: String
)

/** 3m bars are a sampling source only; this engine has no fixed prediction or exit horizon. */
internal object ShortTermMovementIntelligence {
    const val INPUT_INTERVAL = "3m"
    const val MIN_GROSS_MOVE_PCT = 0.40
    private const val MIN_STOP_PCT = 0.05
    private const val MAX_STOP_PCT = 0.80

    fun analyze(candles: List<OhlcCandle>, spreadPct: Double): ShortTermMovementPlan? {
        if (candles.size < 30 || !candles.all(::validCandle)) return null
        val slippageRate = NetProfitPolicy.effectiveSlippageRate(spreadPct) ?: return null
        val closes = candles.map { it.close }
        val last = candles.last()
        val price = last.close
        val fastEma = ema(closes, 8)
        val slowEma = ema(closes, 21)
        val rsiNow = rsi(closes, 7)
        val rsiSlope = rsiNow - rsi(closes.dropLast(2), 7)
        val macdNow = ema(closes, 8) - ema(closes, 21)
        val macdBefore = ema(closes.dropLast(2), 8) - ema(closes.dropLast(2), 21)
        val momentumPct = (price / closes[closes.lastIndex - 3] - 1.0) * 100.0
        val volumeBase = median(candles.dropLast(1).takeLast(20).map { it.volume })
        val relativeVolume = if (volumeBase > 0.0) last.volume / volumeBase else 1.0
        val atr = atr(candles.takeLast(15))
        val atrPct = atr / price * 100.0
        if (!atrPct.isFinite() || atrPct !in 0.015..5.0) return null

        val prior = candles.dropLast(1).takeLast(6)
        val priorHigh = prior.maxOf { it.high }
        val priorLow = prior.minOf { it.low }
        val rangePct = (priorHigh - priorLow) / price * 100.0
        val barRange = (last.high - last.low).coerceAtLeast(1e-12)
        val body = abs(last.close - last.open) / barRange
        val location = (last.close - last.low) / barRange
        val bull = last.close > last.open && body >= 0.25 && location >= 0.58
        val bear = last.close < last.open && body >= 0.25 && location <= 0.42
        val vwap = rollingVwap(candles.takeLast(12))

        val longVotes = listOf(
            fastEma > slowEma, rsiNow in 45.0..88.0 && rsiSlope >= -0.10,
            momentumPct > 0.005, macdNow > 0.0 || macdNow >= macdBefore,
            relativeVolume >= 0.90, bull || last.close > priorHigh, price >= vwap
        ).count { it }
        val shortVotes = listOf(
            fastEma < slowEma, rsiNow in 12.0..55.0 && rsiSlope <= 0.10,
            momentumPct < -0.005, macdNow < 0.0 || macdNow <= macdBefore,
            relativeVolume >= 0.90, bear || last.close < priorLow, price <= vwap
        ).count { it }
        val side = when {
            longVotes >= 4 && longVotes >= shortVotes + 1 -> "LONG"
            shortVotes >= 4 && shortVotes >= longVotes + 1 -> "SHORT"
            else -> return null
        }
        if (!WrongWayTradeGuard.assess(candles, side).accepted) return null

        val grossCapacity = max(atrPct * 3.8, max(rangePct * 1.10, abs(momentumPct) * 1.80))
        if (!grossCapacity.isFinite() || grossCapacity < MIN_GROSS_MOVE_PCT) return null
        val target = if (side == "LONG") price * 1.004 else price * 0.996
        val expectedNet = NetProfitPolicy.netReturnPct(
            side, price, target, NetProfitPolicy.FEE_PER_SIDE_RATE, slippageRate
        ) ?: return null
        if (expectedNet <= 0.0) return null
        val structure = candles.takeLast(6)
        val stop = if (side == "LONG") structure.minOf { it.low } - atr * 0.05
            else structure.maxOf { it.high } + atr * 0.05
        val stopPct = abs(price - stop) / price * 100.0
        if (!stopPct.isFinite() || stopPct !in MIN_STOP_PCT..MAX_STOP_PCT) return null
        val votes = if (side == "LONG") longVotes else shortVotes
        val score = (50.0 + votes * 6.0 + min(8.0, max(0.0, (relativeVolume - 1.0) * 3.0))).coerceIn(0.0, 96.0)
        val move = price * grossCapacity / 100.0
        val pullback = if (side == "LONG") price - atr * 0.10 else price + atr * 0.10
        val confirmation = if (side == "LONG") price + atr * 0.05 else price - atr * 0.05
        val reason = "Adaptive momentum · $votes/7 checks · RSI7 %.1f".format(rsiNow) +
            " · RVOL %.2fx".format(relativeVolume) + " · ATR %.3f%%".format(atrPct) +
            " · move capacity %.2f%%".format(grossCapacity) +
            " · estimated net at 0.40%% gross %.3f%%".format(expectedNet)
        return ShortTermMovementPlan(
            side, score, price, target, stop, stopPct, pullback, confirmation,
            price - move, price + move, grossCapacity, expectedNet, spreadPct, reason
        )
    }

    private fun validCandle(c: OhlcCandle): Boolean =
        c.open.isFinite() && c.high.isFinite() && c.low.isFinite() && c.close.isFinite() &&
            c.volume.isFinite() && c.open > 0.0 && c.low > 0.0 &&
            c.high >= max(c.open, c.close) && c.low <= min(c.open, c.close) && c.volume >= 0.0
    private fun ema(v: List<Double>, p: Int): Double {
        if (v.size < p) return Double.NaN
        val k = 2.0 / (p + 1.0)
        var e = v.take(p).average()
        for (i in p until v.size) e = v[i] * k + e * (1.0 - k)
        return e
    }
    private fun rsi(v: List<Double>, p: Int): Double {
        if (v.size <= p) return 50.0
        var gain = 0.0; var loss = 0.0
        for (i in 1..p) { val d = v[i] - v[i-1]; if (d > 0.0) gain += d else loss -= d }
        gain /= p; loss /= p
        for (i in p+1 until v.size) {
            val d = v[i] - v[i-1]
            gain = (gain * (p-1) + max(d,0.0)) / p
            loss = (loss * (p-1) + max(-d,0.0)) / p
        }
        return when { loss <= 1e-12 && gain <= 1e-12 -> 50.0; loss <= 1e-12 -> 100.0;
            gain <= 1e-12 -> 0.0; else -> 100.0 - 100.0 / (1.0 + gain/loss) }
    }
    private fun atr(v: List<OhlcCandle>): Double = v.drop(1).mapIndexed { i,c ->
        val prev=v[i].close
        max(c.high-c.low,max(abs(c.high-prev),abs(c.low-prev)))
    }.average()
    private fun rollingVwap(v: List<OhlcCandle>): Double {
        val vol=v.sumOf{it.volume}
        if(vol<=0.0)return v.map{it.close}.average()
        return v.sumOf{((it.high+it.low+it.close)/3.0)*it.volume}/vol
    }
    private fun median(v: List<Double>): Double {
        val a=v.filter{it.isFinite()&&it>0.0}.sorted()
        if(a.isEmpty())return 0.0
        val m=a.size/2
        return if(a.size%2==0)(a[m-1]+a[m])/2.0 else a[m]
    }
}
