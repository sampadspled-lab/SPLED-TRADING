#!/usr/bin/env python3
"""Apply false-breakout intelligence to the restored SPLED v2.10 Kotlin engine.

Hard-rejects excessive sweep excursion / structural stop risk above 1.50%.
The stop is anchored beyond the actual 15m sweep extreme, not the tiny
three-candle confirmation micro-swing.
"""
from pathlib import Path

SOURCE = Path(".work/source/app/src/main/java/com/spledtrading/app/MainActivity.kt")
text = SOURCE.read_text(encoding="utf-8")

def replace_exact(old: str, new: str, label: str, count: int = 1) -> None:
    global text
    actual = text.count(old)
    if actual != count:
        raise SystemExit(
            f"Refusing non-v2.10 source for {label}: expected {count}, found {actual}"
        )
    text = text.replace(old, new, count)

# Extend only the returned signal diagnostics; existing call sites continue to compile.
replace_exact(
'''    val reason: String
)''',
'''    val reason: String,
    val falseBreakoutScore: Double = 0.0,
    val breakoutDepthPct: Double = 0.0,
    val wickRejectionRatio: Double = 0.0,
    val closeLocation: Double = 0.0,
    val bodyRatio: Double = 0.0,
    val trendAligned: Boolean = false
)''',
"SweepSetup diagnostics"
)

profile_block = '''/**
 * Deterministic false-breakout rejection profile. Scores are ranking gates,
 * not calibrated probabilities. All measurements use closed candles only.
 */
internal data class FalseBreakoutProfile(
    val name: String,
    val maxRiskPct: Double = 1.50,
    val minimumScore: Double = 0.0,
    val minCloseLocation: Double = 0.0,
    val minWickRejection: Double = 0.0,
    val minBodyRatio: Double = 0.0,
    val minFlow5Aligned: Double = -1.0,
    val minFlow15Aligned: Double = -1.0,
    val requireVwapAligned: Boolean = false,
    val requireTrendAligned: Boolean = false,
    val applyCooldown: Boolean = true
) {
    fun accepts(s: SweepSetup): Boolean {
        if (s.riskPct > maxRiskPct || s.breakoutDepthPct > maxRiskPct) return false
        if (s.falseBreakoutScore < minimumScore) return false
        if (s.closeLocation < minCloseLocation) return false
        if (s.wickRejectionRatio < minWickRejection) return false
        if (s.bodyRatio < minBodyRatio) return false
        if (s.flow5Aligned < minFlow5Aligned || s.flow15Aligned < minFlow15Aligned) return false
        if (requireVwapAligned && !s.vwapAligned) return false
        if (requireTrendAligned && !s.trendAligned) return false
        return true
    }

    companion object {
        // Candidate profile is used by research to evaluate alternative gates.
        // The production default is BALANCED; test-only profiles do not change
        // the APK unless explicitly passed by the caller.
        val CANDIDATE = FalseBreakoutProfile(
            name = "CANDIDATE", minimumScore = 0.0,
            minCloseLocation = 0.0, minWickRejection = 0.0, minBodyRatio = 0.0,
            minFlow5Aligned = -1.0, minFlow15Aligned = -1.0,
            applyCooldown = false
        )
        val STRUCTURE_ONLY = FalseBreakoutProfile(
            name = "STRUCTURE_ONLY", minimumScore = 42.0,
            minCloseLocation = 0.52, minWickRejection = 0.08, minBodyRatio = 0.10,
            minFlow5Aligned = -0.20, minFlow15Aligned = -0.25
        )
        val BALANCED = FalseBreakoutProfile(
            name = "BALANCED", minimumScore = 55.0,
            minCloseLocation = 0.56, minWickRejection = 0.10, minBodyRatio = 0.12,
            minFlow5Aligned = -0.12, minFlow15Aligned = -0.15
        )
        val PRECISION = FalseBreakoutProfile(
            name = "PRECISION", minimumScore = 64.0,
            minCloseLocation = 0.62, minWickRejection = 0.16, minBodyRatio = 0.18,
            minFlow5Aligned = -0.05, minFlow15Aligned = -0.08
        )
        val STRICT = FalseBreakoutProfile(
            name = "STRICT", minimumScore = 74.0,
            minCloseLocation = 0.68, minWickRejection = 0.22, minBodyRatio = 0.24,
            minFlow5Aligned = 0.0, minFlow15Aligned = 0.0,
            requireVwapAligned = true, requireTrendAligned = true
        )
    }
}

'''
marker = "/** Deterministic implementation of the validated Test-1 rules. POC is informational only. */"
replace_exact(marker, profile_block + marker, "profile class insertion")

replace_exact("private const val MAX_STOP_PCT = 1.20", "private const val MAX_STOP_PCT = 1.50", "1.50% structural risk cap")
replace_exact(
'''    fun evaluate(symbol: String, rows: List<SweepCandle>, nowMs: Long = System.currentTimeMillis()): SweepSetup? {''',
'''    fun evaluate(
        symbol: String,
        rows: List<SweepCandle>,
        nowMs: Long = System.currentTimeMillis(),
        falseBreakoutProfile: FalseBreakoutProfile = FalseBreakoutProfile.BALANCED
    ): SweepSetup? {
''',
"engine profile parameter"
)

old_stop = '''        // Test-1 stop: low/high of the 3 candles from reclaim through the two confirms,
        // with a 0.10 x ATR buffer beyond the micro swing.
        val micro = rows.subList(i, i + 3)
        val stop = if (longSignal) micro.minOf { it.low } - 0.10 * atr
                    else micro.maxOf { it.high } + 0.10 * atr
        if ((longSignal && stop >= entry) || (!longSignal && stop <= entry)) return null
        val riskPct = abs(entry - stop) / entry * 100.0
        if (!riskPct.isFinite() || riskPct <= 0.0 || riskPct > MAX_STOP_PCT) return null
'''
new_stop = '''        // Structural invalidation sits beyond the actual 15m sweep extreme.
        // A shallow 3-candle micro stop can be hit by normal noise while the
        // liquidity sweep remains valid; the sweep extreme is the true thesis boundary.
        val stopBuffer = 0.15 * atr
        val stop = if (longSignal) sweepExtreme - stopBuffer else sweepExtreme + stopBuffer
        if ((longSignal && stop >= entry) || (!longSignal && stop <= entry)) return null
        val riskPct = abs(entry - stop) / entry * 100.0
        val breakoutDepthPct = abs(reference - sweepExtreme) / entry * 100.0
        // Hard reject: never accept a false-breakout excursion or required
        // structural stop beyond 1.50%, regardless of score.
        if (!riskPct.isFinite() || riskPct <= 0.0) return null
        if (riskPct > MAX_STOP_PCT) {
            rejectedByStructuralCap++
            return null
        }
        if (!breakoutDepthPct.isFinite() || breakoutDepthPct > MAX_STOP_PCT) {
            rejectedBySweepDepthCap++
            return null
        }
'''
replace_exact(old_stop, new_stop, "sweep-extreme structural stop")

old_tail = '''        val poc = pocBin * step
        val pocAligned = sign * (rows[i].close - poc) >= 0.0

        val lastSignalTime = rows[i].openTime
        val cooldownKey = "$symbol:$side"
        val priorSignalTime = lastSignalBySide[cooldownKey]
        if (priorSignalTime != null && lastSignalTime != priorSignalTime && lastSignalTime - priorSignalTime < SIGNAL_COOLDOWN_MS) return null
        lastSignalBySide[cooldownKey] = lastSignalTime

        val target = entry * (1.0 + sign * TARGET_PCT / 100.0)
        // Score is a deterministic ranking aid, never a calibrated win probability.
        val score = 70.0 // ranking placeholder only; no extra unvalidated hard filter
        val reason = "1m sweep + 2-close reclaim · ATR ${"%.2f".format(atrPct)}% · 5m volume ${"%.2f".format(volumeRatio)}x · SL ${"%.2f".format(riskPct)}% · POC ${if (pocAligned) "aligned" else "not aligned"}"
        return SweepSetup(
            symbol, side, entry, stop, target, riskPct, atrPct, volumeRatio,
            abs(reference - sweepExtreme) / atr, recent.minOf { it.low }, recent.maxOf { it.high },
            pocAligned, flow5, flow15, vwapAligned, lastSignalTime, score, reason
        )
'''
new_tail = '''        val poc = pocBin * step
        val pocAligned = sign * (rows[i].close - poc) >= 0.0

        // Reclaim-candle rejection quality: close location, body participation
        // and wick rejection. LONG/SHORT are mirrored into the same 0..1 scale.
        val reclaim = rows[i]
        val candleRange = (reclaim.high - reclaim.low).coerceAtLeast(1e-12)
        val bodyRatio = abs(reclaim.close - reclaim.open) / candleRange
        val rawCloseLocation = (reclaim.close - reclaim.low) / candleRange
        val closeLocation = if (longSignal) rawCloseLocation else 1.0 - rawCloseLocation
        val wickRejectionRatio = if (longSignal) {
            (kotlin.math.min(reclaim.open, reclaim.close) - reclaim.low).coerceAtLeast(0.0) / candleRange
        } else {
            (reclaim.high - kotlin.math.max(reclaim.open, reclaim.close)).coerceAtLeast(0.0) / candleRange
        }

        // EMA20/EMA50 trend from the last closed confirmation candle (i+2);
        // the currently opening entry candle i+3 is never used.
        fun closedEma(endIndex: Int, period: Int): Double {
            val startIndex = (endIndex - period * 3 + 1).coerceAtLeast(0)
            var value = rows[startIndex].close
            val alpha = 2.0 / (period + 1.0)
            for (k in (startIndex + 1)..endIndex) {
                value = alpha * rows[k].close + (1.0 - alpha) * value
            }
            return value
        }
        val ema20 = closedEma(i + 2, 20)
        val ema50 = closedEma(i + 2, 50)
        val trendAligned = if (longSignal) ema20 >= ema50 else ema20 <= ema50

        // Deterministic evidence score; this is NOT a win probability.
        var falseBreakoutScore = 35.0
        falseBreakoutScore += when {
            closeLocation >= 0.75 -> 12.0
            closeLocation >= 0.62 -> 8.0
            closeLocation >= 0.55 -> 4.0
            else -> 0.0
        }
        falseBreakoutScore += when {
            wickRejectionRatio >= 0.30 -> 12.0
            wickRejectionRatio >= 0.18 -> 8.0
            wickRejectionRatio >= 0.10 -> 4.0
            else -> 0.0
        }
        falseBreakoutScore += when {
            bodyRatio >= 0.45 -> 8.0
            bodyRatio >= 0.25 -> 5.0
            bodyRatio >= 0.15 -> 2.0
            else -> 0.0
        }
        falseBreakoutScore += when {
            flow5 >= 0.20 -> 10.0
            flow5 >= 0.10 -> 7.0
            flow5 >= 0.0 -> 4.0
            else -> 0.0
        }
        falseBreakoutScore += when {
            flow15 >= 0.10 -> 8.0
            flow15 >= 0.0 -> 5.0
            else -> 0.0
        }
        if (vwapAligned) falseBreakoutScore += 7.0
        if (trendAligned) falseBreakoutScore += 8.0
        if (pocAligned) falseBreakoutScore += 3.0
        falseBreakoutScore += when {
            volumeRatio >= 3.0 -> 5.0
            volumeRatio >= 2.0 -> 3.0
            else -> 1.0
        }
        val sweepDepthAtr = abs(reference - sweepExtreme) / atr
        falseBreakoutScore += when {
            sweepDepthAtr in 0.10..1.00 -> 5.0
            sweepDepthAtr <= 1.50 -> 2.0
            else -> 0.0
        }
        falseBreakoutScore += when {
            riskPct <= 0.75 -> 5.0
            riskPct <= 1.00 -> 3.0
            else -> 1.0
        }
        falseBreakoutScore = falseBreakoutScore.coerceIn(0.0, 100.0)

        val lastSignalTime = rows[i].openTime
        val target = entry * (1.0 + sign * TARGET_PCT / 100.0)
        // Score remains a deterministic ranking aid, not a calibrated probability.
        val score = falseBreakoutScore
        val reason = "1m sweep + 2-close reclaim · FB score ${"%.0f".format(falseBreakoutScore)} · sweep ${"%.2f".format(breakoutDepthPct)}% · ATR ${"%.2f".format(atrPct)}% · flow5 ${"%.2f".format(flow5)} · SL ${"%.2f".format(riskPct)}%"
        val setup = SweepSetup(
            symbol, side, entry, stop, target, riskPct, atrPct, volumeRatio,
            sweepDepthAtr, recent.minOf { it.low }, recent.maxOf { it.high },
            pocAligned, flow5, flow15, vwapAligned, lastSignalTime, score, reason,
            falseBreakoutScore, breakoutDepthPct, wickRejectionRatio,
            closeLocation, bodyRatio, trendAligned
        )
        if (!falseBreakoutProfile.accepts(setup)) return null

        if (falseBreakoutProfile.applyCooldown) {
            val cooldownKey = "$symbol:$side"
            val priorSignalTime = lastSignalBySide[cooldownKey]
            if (priorSignalTime != null && lastSignalTime != priorSignalTime &&
                lastSignalTime - priorSignalTime < SIGNAL_COOLDOWN_MS) return null
            lastSignalBySide[cooldownKey] = lastSignalTime
        }
        return setup
'''
replace_exact(old_tail, new_tail, "false-breakout scoring and profile acceptance")

# Add an explicit replay-only reset so independent profile evaluations do not
# inherit cooldown state from a previous test pass.
replace_exact(
'''    private val lastSignalBySide = java.util.concurrent.ConcurrentHashMap<String, Long>()

    fun evaluate(''',
'''    private val lastSignalBySide = java.util.concurrent.ConcurrentHashMap<String, Long>()
    internal var rejectedByStructuralCap: Long = 0L
        private set
    internal var rejectedBySweepDepthCap: Long = 0L
        private set

    fun resetReplayState() {
        lastSignalBySide.clear()
        rejectedByStructuralCap = 0L
        rejectedBySweepDepthCap = 0L
    }

    fun evaluate(''',
"cooldown reset hook"
)

required = [
    "MAX_STOP_PCT = 1.50",
    "sweepExtreme - stopBuffer",
    "sweepExtreme + stopBuffer",
    "breakoutDepthPct > MAX_STOP_PCT",
    "rejectedByStructuralCap++",
    "rejectedBySweepDepthCap++",
    "wickRejectionRatio",
    "trendAligned",
    "FalseBreakoutProfile.BALANCED"
]
for marker in required:
    if marker not in text:
        raise SystemExit(f"False-breakout integration incomplete: missing {marker}")

SOURCE.write_text(text, encoding="utf-8")
print("PASS: 1.50% maximum risk and breakout excursion rejection integrated.")
print("PASS: Structural stop anchored beyond 15m sweep extreme with 0.15 ATR buffer.")
print("PASS: Reclaim wick/body/close-location, taker flow, VWAP, POC and EMA trend scored.")
