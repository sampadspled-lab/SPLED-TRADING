package com.spledtrading.app

import kotlin.math.abs
import kotlin.math.max

internal data class ShortHorizonConfirmation(
    val accepted: Boolean,
    val reason: String,
    val signedMomentumPct: Double,
    val emaStretchPct: Double,
    val alignedBars: Int = 0,
    val atrPct: Double = Double.NaN,
    val directionalCloseLocation: Double = Double.NaN,
    val directionalEmaSlopePct: Double = Double.NaN
)

/**
 * Independent 1-minute execution-timing check for a 3-minute strategy setup.
 * All input candles must already be closed. It confirms continuation and rejects
 * a fresh 3-minute signal when the immediate micro-trend has already turned.
 */
internal object ShortHorizonConfirmationPolicy {
    const val MAX_ESTIMATED_TARGET_MINUTES = 12.0
    private const val CONSERVATIVE_SPEED_FACTOR = 0.70

    /** The signed momentum spans five one-minute intervals; discount it before forecasting. */
    fun estimateMinutesToTarget(targetGrossPct: Double, signedMomentumPct: Double): Double? {
        if (!targetGrossPct.isFinite() || targetGrossPct <= 0.0 ||
            !signedMomentumPct.isFinite() || signedMomentumPct <= 0.0
        ) return null
        val conservativeMovePerMinute = (signedMomentumPct / 5.0) * CONSERVATIVE_SPEED_FACTOR
        if (!conservativeMovePerMinute.isFinite() || conservativeMovePerMinute <= 0.0) return null
        return (targetGrossPct / conservativeMovePerMinute)
            .takeIf { it.isFinite() && it > 0.0 }
    }

    fun assess(side: String, candles: List<OhlcCandle>): ShortHorizonConfirmation {
        fun reject(
            reason: String,
            momentum: Double = 0.0,
            stretch: Double = 0.0,
            alignedBars: Int = 0,
            atrPct: Double = Double.NaN,
            closeLocation: Double = Double.NaN,
            emaSlope: Double = Double.NaN
        ) = ShortHorizonConfirmation(
            false, reason, momentum, stretch, alignedBars, atrPct, closeLocation, emaSlope
        )

        if (side != "LONG" && side != "SHORT") return reject("invalid side")
        if (candles.size < 6) return reject("fewer than six completed 1m bars")
        val bars = candles.takeLast(6)
        if (bars.any {
                !it.open.isFinite() || !it.high.isFinite() || !it.low.isFinite() ||
                    !it.close.isFinite() || it.open <= 0.0 || it.low <= 0.0 ||
                    it.high < max(it.open, it.close) || it.low > minOf(it.open, it.close) ||
                    !it.volume.isFinite() || it.volume < 0.0
            }
        ) return reject("invalid 1m OHLCV")

        val closes = bars.map { it.close }
        val last = bars.last()
        val fastNow = ema(closes, 5)
        val fastBefore = ema(closes.dropLast(1), 5)
        val signedMomentum = (last.close / bars.first().open - 1.0) * 100.0 *
            if (side == "LONG") 1.0 else -1.0
        val stretch = abs(last.close - fastNow) / last.close * 100.0
        val atr = bars.drop(1).mapIndexed { index, candle ->
            max(candle.high - candle.low, max(
                abs(candle.high - bars[index].close),
                abs(candle.low - bars[index].close)
            ))
        }.average()
        val atrPct = atr / last.close * 100.0
        if (!atrPct.isFinite() || atrPct <= 0.0) return reject("invalid 1m volatility", signedMomentum, stretch)

        val momentumFloor = max(0.025, atrPct * 0.10)
        val maximumStretch = max(0.10, atrPct * 1.50)
        val range = (last.high - last.low).coerceAtLeast(1e-12)
        val closeLocation = (last.close - last.low) / range
        val lastBarConfirms = if (side == "LONG") {
            last.close > last.open && closeLocation >= 0.55
        } else {
            last.close < last.open && closeLocation <= 0.45
        }
        val lastThree = bars.takeLast(3)
        val alignedBars = lastThree.count {
            if (side == "LONG") it.close > it.open else it.close < it.open
        }
        val directionSign = if (side == "LONG") 1.0 else -1.0
        val directionalEmaSlope = directionSign * (fastNow / fastBefore - 1.0) * 100.0
        val directionalCloseLocation = if (side == "LONG") closeLocation else 1.0 - closeLocation
        val trendAligned = if (side == "LONG") {
            last.close > fastNow && fastNow > fastBefore
        } else {
            last.close < fastNow && fastNow < fastBefore
        }

        if (signedMomentum < momentumFloor) {
            return reject("1m momentum is weak or opposite", signedMomentum, stretch, alignedBars, atrPct, directionalCloseLocation, directionalEmaSlope)
        }
        if (!trendAligned) return reject("1m EMA5 micro-trend is not aligned", signedMomentum, stretch, alignedBars, atrPct, directionalCloseLocation, directionalEmaSlope)
        if (alignedBars < 2 || !lastBarConfirms) {
            return reject("last 1m candles do not confirm continuation", signedMomentum, stretch, alignedBars, atrPct, directionalCloseLocation, directionalEmaSlope)
        }
        if (!stretch.isFinite() || stretch > maximumStretch) {
            return reject("entry would chase an extended 1m move", signedMomentum, stretch, alignedBars, atrPct, directionalCloseLocation, directionalEmaSlope)
        }
        return ShortHorizonConfirmation(
            true,
            "1m continuation confirmed · momentum %.3f%% · EMA stretch %.3f%%".format(signedMomentum, stretch),
            signedMomentum,
            stretch,
            alignedBars,
            atrPct,
            directionalCloseLocation,
            directionalEmaSlope
        )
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
