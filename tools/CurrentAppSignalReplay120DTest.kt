package com.spledtrading.app

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.io.FileInputStream
import java.util.Locale
import java.util.zip.GZIPInputStream
import kotlin.math.abs
import kotlin.math.ln1p
import kotlin.math.max
import kotlin.math.min

/**
 * Replays the exact SweepReclaimEngine compiled into the v2.10 APK.
 * Signals are evaluated once per 1m bar, five seconds after its open, using
 * the same 250-klines window, 24h ticker ranking and top-7 signal display cap.
 */
class CurrentAppSignalReplay120DTest {
    private data class SymbolData(
        val candles: List<SweepCandle>,
        val quotePrefix: DoubleArray
    )

    private data class RankedSymbol(
        val symbol: String,
        val data: SymbolData,
        val index: Int,
        val rankScore: Double,
        val universeOrder: Int
    )

    private data class Outcome(
        val result: String,
        val touch03Minute: Int?,
        val targetMinute: Int?,
        val stopMinute: Int?,
        val exitReference: Double,
        val netPct: Double
    )

    private data class Event(
        val timeMs: Long,
        val symbol: String,
        val side: String,
        val entry: Double,
        val paperEntry: Double,
        val stop: Double,
        val riskPct: Double,
        val atrPct: Double,
        val volumeRatio: Double,
        val touch03Minute: Int?,
        val targetMinute: Int?,
        val stopMinute: Int?,
        val result: String,
        val netPct: Double
    )

    @Test
    fun replayExactV210SignalsFor120DaysWithAppStopCap() {
        val input = File("src/test/resources/v210_120d_klines.csv.gz")
        assertTrue("120-day Binance USD-M candle file is missing: ${input.absolutePath}", input.isFile)

        val mutable = linkedMapOf<String, MutableList<SweepCandle>>()
        GZIPInputStream(FileInputStream(input)).bufferedReader().useLines { lines ->
            lines.drop(1).forEach { line ->
                val p = line.split(',')
                if (p.size >= 10) {
                    val symbol = p[0]
                    val candle = SweepCandle(
                        p[1].toLong(), p[2].toDouble(), p[3].toDouble(), p[4].toDouble(),
                        p[5].toDouble(), p[6].toDouble(), p[7].toLong(),
                        p[8].toDouble(), p[9].toDouble()
                    )
                    mutable.getOrPut(symbol) { mutableListOf() }.add(candle)
                }
            }
        }

        val universe = mutable.mapValues { (_, rows) ->
            val candles = rows.sortedBy { it.openTime }
            val prefix = DoubleArray(candles.size + 1)
            for (i in candles.indices) prefix[i + 1] = prefix[i] + candles[i].quoteVolume
            SymbolData(candles, prefix)
        }
        assertTrue("No historical symbols were loaded", universe.isNotEmpty())
        assertTrue("BTCUSDT history missing; cannot establish common scan timeline", universe.containsKey("BTCUSDT"))

        val testStart = java.time.Instant.parse("2026-08-22T23:59:59.999Z").toEpochMilli()
        val testEnd = java.time.Instant.parse("2026-12-20T23:59:59.999Z").toEpochMilli()
        val minuteMs = 60_000L
        val holdMinutes = 60 // MainActivity.kt: MAX_HOLD_MS = 60 minutes
        val targetPct = 0.50 // PaperEngine exits at +0.50%
        val touchPct = 0.30
        val stopCapPct = 1.20 // exact app cap; stricter than requested 1.50%
        val entrySlip = 0.0005 // exact PaperEngine slipRate
        val exitSlip = 0.0005
        val feePerSide = 0.00075 // exact PaperEngine feeRate

        val timeline = universe.getValue("BTCUSDT").candles.map { it.openTime }
        val events = mutableListOf<Event>()
        var scanMinutes = 0
        var eligiblePairsTotal = 0L
        var engineSignals = 0L
        var top7Visible = 0L
        var hiddenByTop7 = 0L
        var paperEntryRejectedByPostSlipRisk = 0L
        var incompleteOutcomes = 0L

        for (ts in timeline) {
            if (ts < testStart || ts > testEnd) continue
            scanMinutes++

            val ranked = mutableListOf<RankedSymbol>()
            var order = 0
            for ((symbol, data) in universe) {
                val rows = data.candles
                val idx = rows.binarySearchBy(ts) { it.openTime }
                if (idx < 1_440 + 249 || idx + holdMinutes >= rows.size) {
                    order++
                    continue
                }
                if (rows[idx].openTime != ts ||
                    rows[idx].openTime - rows[idx - 249].openTime != 249L * minuteMs ||
                    rows[idx].openTime - rows[idx - 1_440].openTime != 1_440L * minuteMs) {
                    order++
                    continue
                }

                // Reproduce Binance /fapi/v1/ticker/24hr ranking inside the
                // historical 60-pair universe: |24h change|*0.70 + ln(1+quoteVolume)*0.30.
                val quoteVolume24h = data.quotePrefix[idx + 1] - data.quotePrefix[idx - 1_439]
                if (quoteVolume24h < 1_000_000.0) {
                    order++
                    continue
                }
                val oldOpen = rows[idx - 1_440].open
                val priceNow = rows[idx].open
                if (oldOpen <= 0.0 || priceNow <= 0.0) {
                    order++
                    continue
                }
                val changePct = abs((priceNow / oldOpen - 1.0) * 100.0)
                val rank = changePct * 0.70 + ln1p(quoteVolume24h) * 0.30
                ranked.add(RankedSymbol(symbol, data, idx, rank, order))
                order++
            }
            ranked.sortWith(compareByDescending<RankedSymbol> { it.rankScore }.thenBy { it.universeOrder })
            val deep = ranked.take(250) // app takes top 500, then analyses top 250
            eligiblePairsTotal += deep.size.toLong()

            val generated = mutableListOf<Pair<RankedSymbol, SweepSetup>>()
            for (candidate in deep) {
                val rows = candidate.data.candles
                val window = rows.subList(candidate.index - 249, candidate.index + 1)
                val setup = SweepReclaimEngine.evaluate(
                    candidate.symbol,
                    window,
                    candidate.data.candles[candidate.index].openTime + 5_000L
                )
                if (setup != null) generated.add(candidate to setup)
            }

            // Current app's score is a fixed 70 ranking placeholder, so sorting
            // by score preserves ticker-rank order; the UI displays at most 7.
            engineSignals += generated.size.toLong()
            val visible = generated.take(7)
            top7Visible += visible.size.toLong()
            hiddenByTop7 += max(0, generated.size - visible.size).toLong()

            for ((candidate, setup) in visible) {
                val sign = if (setup.side == "LONG") 1.0 else -1.0
                val paperEntry = setup.entry * (1.0 + sign * entrySlip)
                val actualStopDistancePct = abs(paperEntry - setup.stop) / paperEntry * 100.0

                // Match PaperEngine.enter(): it also checks the post-slippage
                // risk distance against the same 1.20% cap.
                if (setup.riskPct > stopCapPct || actualStopDistancePct > stopCapPct) {
                    paperEntryRejectedByPostSlipRisk++
                    continue
                }

                val rows = candidate.data.candles
                val idx = candidate.index
                if (idx + holdMinutes >= rows.size) {
                    incompleteOutcomes++
                    continue
                }

                val touch03Level = paperEntry * (1.0 + sign * touchPct / 100.0)
                val targetLevel = paperEntry * (1.0 + sign * targetPct / 100.0)
                var touch03Minute: Int? = null
                var targetMinute: Int? = null
                var stopMinute: Int? = null
                var result = "TIME_EXIT"
                var exitReference = rows[idx + holdMinutes].open

                // Use 1m high/low to detect barriers. If both SL and a target
                // are inside the same minute, conservatively record SL first.
                for (step in 0 until holdMinutes) {
                    val bar = rows[idx + step]
                    val stopNow = if (setup.side == "LONG") bar.low <= setup.stop else bar.high >= setup.stop
                    if (stopNow) {
                        stopMinute = step + 1
                        result = "SL_FIRST"
                        exitReference = setup.stop
                        break
                    }

                    val touch03 = if (setup.side == "LONG") bar.high >= touch03Level else bar.low <= touch03Level
                    if (touch03 && touch03Minute == null) touch03Minute = step + 1

                    val targetNow = if (setup.side == "LONG") bar.high >= targetLevel else bar.low <= targetLevel
                    if (targetNow) {
                        targetMinute = step + 1
                        result = "TARGET"
                        exitReference = targetLevel
                        break
                    }
                }

                // At exactly 60 minutes MainActivity checks stop, then target,
                // then time exit. Use the new candle's open as the live price.
                if (result == "TIME_EXIT") {
                    val boundaryPrice = rows[idx + holdMinutes].open
                    val stopNow = if (setup.side == "LONG") boundaryPrice <= setup.stop else boundaryPrice >= setup.stop
                    val touch03 = if (setup.side == "LONG") boundaryPrice >= touch03Level else boundaryPrice <= touch03Level
                    val targetNow = if (setup.side == "LONG") boundaryPrice >= targetLevel else boundaryPrice <= targetLevel
                    when {
                        stopNow -> {
                            stopMinute = holdMinutes
                            result = "SL_FIRST"
                            exitReference = boundaryPrice
                        }
                        targetNow -> {
                            touch03Minute = touch03Minute ?: holdMinutes
                            targetMinute = holdMinutes
                            result = "TARGET"
                            exitReference = boundaryPrice
                        }
                        else -> {
                            if (touch03 && touch03Minute == null) touch03Minute = holdMinutes
                            exitReference = boundaryPrice
                        }
                    }
                }

                // Mirror PaperEngine's adverse exit slippage and two 0.075% fees.
                val exitFill = exitReference * (1.0 - sign * exitSlip)
                val grossPct = if (setup.side == "LONG") {
                    (exitFill / paperEntry - 1.0) * 100.0
                } else {
                    (paperEntry / exitFill - 1.0) * 100.0
                }
                val feePct = feePerSide * 100.0 + feePerSide * 100.0 * (exitFill / paperEntry)
                val netPct = grossPct - feePct

                events.add(
                    Event(
                        rows[idx].openTime, candidate.symbol, setup.side, setup.entry,
                        paperEntry, setup.stop, actualStopDistancePct, setup.atrPct,
                        setup.volumeRatio, touch03Minute, targetMinute, stopMinute,
                        result, netPct
                    )
                )
            }
        }

        val reportDir = File("build/reports/v210-current-app-signal-replay")
        reportDir.mkdirs()
        val csv = File(reportDir, "events.csv")
        csv.bufferedWriter().use { out ->
            out.appendLine("entry_time_utc,symbol,side,signal_entry,paper_entry,stop,stop_distance_pct,atr_pct,volume_ratio_5m,touch_03_min,target_050_min,sl_min,result,net_pct")
            events.forEach { e ->
                out.appendLine(
                    "${java.time.Instant.ofEpochMilli(e.timeMs)},${e.symbol},${e.side}," +
                        "${e.entry},${e.paperEntry},${e.stop},${e.riskPct},${e.atrPct}," +
                        "${e.volumeRatio},${e.touch03Minute ?: ""},${e.targetMinute ?: ""}," +
                        "${e.stopMinute ?: ""},${e.result},${e.netPct}"
                )
            }
        }

        val n = events.size
        fun rate(count: Int): Double = if (n == 0) 0.0 else count * 100.0 / n
        fun countTouchWithin(minutes: Int): Int = events.count {
            it.touch03Minute != null && it.touch03Minute!! <= minutes
        }
        val touch03 = events.count { it.touch03Minute != null }
        val targets = events.count { it.result == "TARGET" }
        val stops = events.count { it.result == "SL_FIRST" }
        val timeExits = events.count { it.result == "TIME_EXIT" }
        val stopDistances = events.map { it.riskPct }.sorted()
        val netValues = events.map { it.netPct }.sorted()
        val touchTimes = events.mapNotNull { it.touch03Minute }.sorted()
        val targetTimes = events.mapNotNull { it.targetMinute }.sorted()
        fun median(values: List<Double>): Double? =
            if (values.isEmpty()) null else values[values.size / 2]
        fun medianInt(values: List<Int>): Double? =
            if (values.isEmpty()) null else values[values.size / 2].toDouble()
        fun fmt(value: Double?): String = value?.let { String.format(Locale.US, "%.2f", it) } ?: "n/a"

        val longEvents = events.filter { it.side == "LONG" }
        val shortEvents = events.filter { it.side == "SHORT" }
        val summary = buildString {
            appendLine("# SPLED v2.10 — Current App Signal Replay (120 days)")
            appendLine()
            appendLine("- App source: restored v2.10.0 source from the exact APK build commit.")
            appendLine("- Historical market: Binance USD-M USDT perpetual 1-minute klines.")
            appendLine("- Window: 2026-08-22 23:59:59.999 UTC to 2026-12-20 23:59:59.999 UTC.")
            appendLine("- Universe: first ${universe.size} curated USDT-M symbols from the prior SPLED 120D market universe; dynamic 24h ranking is replayed inside this set.")
            appendLine("- Signal detector: actual compiled SweepReclaimEngine.evaluate() from app source; no Python reimplementation.")
            appendLine("- Engine gates: ATR(14) >= 0.80%; 5m quote-volume ratio >= 1.50; 2 confirmed closes; 15m sweep/reclaim; structural micro-swing stop.")
            appendLine("- SL ceiling: app's unchanged 1.20% maximum (stricter than requested 1.50% ceiling). Post-entry-slippage PaperEngine risk check also applied.")
            appendLine("- App take-profit: +0.50%; max hold: 60 minutes; entry/exit slippage 0.05% each; fees 0.075% per side.")
            appendLine("- Same-minute stop/target collision: conservatively counted SL-first.")
            appendLine("- Signal quality is event-level; three-position portfolio occupancy is not simulated.")
            appendLine()
            appendLine("## Signal funnel")
            appendLine()
            appendLine("| Metric | Count |")
            appendLine("|---|---:|")
            appendLine("| 1m scan timestamps | $scanMinutes |")
            appendLine("| Eligible pair scans | $eligiblePairsTotal |")
            appendLine("| Engine-accepted signals before UI top-7 | $engineSignals |")
            appendLine("| Signals visible after app top-7 cap | $top7Visible |")
            appendLine("| Extra signals hidden by top-7 cap | $hiddenByTop7 |")
            appendLine("| Paper entries rejected after slippage risk check | $paperEntryRejectedByPostSlipRisk |")
            appendLine("| Visible, paper-risk-eligible signals measured | $n |")
            appendLine("| Outcomes skipped for insufficient future data | $incompleteOutcomes |")
            appendLine()
            appendLine("## 60-minute results (actual app target)")
            appendLine()
            appendLine("| Outcome | Count | Rate |")
            appendLine("|---|---:|---:|")
            appendLine("| +0.30% touched before SL | $touch03 | ${fmt(rate(touch03))}% |")
            appendLine("| +0.50% app target before SL | $targets | ${fmt(rate(targets))}% |")
            appendLine("| SL first | $stops | ${fmt(rate(stops))}% |")
            appendLine("| 60m time exit (neither target nor SL) | $timeExits | ${fmt(rate(timeExits))}% |")
            appendLine()
            appendLine("## Speed of +0.30% touch")
            appendLine()
            appendLine("| Horizon | Touches | Rate of measured signals |")
            appendLine("|---|---:|---:|")
            for (h in listOf(5, 15, 30, 60)) {
                val c = countTouchWithin(h)
                appendLine("|${h}m| $c | ${fmt(rate(c))}% |")
            }
            appendLine()
            appendLine("## Risk and return")
            appendLine()
            appendLine("- Mean stop distance: ${fmt(if (n > 0) stopDistances.average() else null)}%.")
            appendLine("- Median stop distance: ${fmt(median(stopDistances))}%.")
            appendLine("- 90th percentile stop distance: ${fmt(if (n > 0) stopDistances[((n - 1) * 0.90).toInt()] else null)}%.")
            appendLine("- Median time to +0.30%: ${fmt(medianInt(touchTimes))} minutes.")
            appendLine("- Median time to +0.50% target: ${fmt(medianInt(targetTimes))} minutes.")
            appendLine("- Mean net return after simulated app fees/slippage: ${fmt(if (n > 0) netValues.average() else null)}%.")
            appendLine("- Median net return after simulated app fees/slippage: ${fmt(median(netValues))}%.")
            appendLine()
            appendLine("## Direction split")
            appendLine()
            appendLine("| Side | Signals | +0.30% before SL | +0.50% target before SL | SL first |")
            appendLine("|---|---:|---:|---:|---:|")
            for ((label, group) in listOf("LONG" to longEvents, "SHORT" to shortEvents)) {
                val size = group.size
                val touch = group.count { it.touch03Minute != null }
                val target = group.count { it.result == "TARGET" }
                val sl = group.count { it.result == "SL_FIRST" }
                val p = { x: Int -> if (size == 0) "n/a" else String.format(Locale.US, "%.2f%%", x * 100.0 / size) }
                appendLine("|$label| $size | ${p(touch)} | ${p(target)} | ${p(sl)} |")
            }
            appendLine()
            appendLine("## Limitations")
            appendLine()
            appendLine("- This is the exact detector and signal ranking logic, replayed on 60 curated symbols rather than the app's full changing top-250 universe.")
            appendLine("- Results are signal-event quality, not a 3-slot concurrent portfolio backtest.")
            appendLine("- Binance 1m OHLC cannot reveal tick order inside a minute; same-minute SL/target collisions are assigned to SL first.")
            appendLine("- Target/SL hit rates are barrier-touch rates; net return approximates the app's paper fill assumptions.")
        }
        File(reportDir, "report.md").writeText(summary)
        File(reportDir, "summary.json").writeText(
            """{
              "window_start_utc":"2026-08-22T23:59:59.999Z",
              "window_end_utc":"2026-12-20T23:59:59.999Z",
              "symbols":${universe.size},
              "scan_minutes":$scanMinutes,
              "eligible_pair_scans":$eligiblePairsTotal,
              "engine_signals_before_top7":$engineSignals,
              "visible_top7_signals":$top7Visible,
              "hidden_by_top7":$hiddenByTop7,
              "paper_risk_rejected":$paperEntryRejectedByPostSlipRisk,
              "measured_signals":$n,
              "touch_03_before_sl_60m":$touch03,
              "touch_03_before_sl_60m_pct":${rate(touch03)},
              "target_050_before_sl_60m":$targets,
              "target_050_before_sl_60m_pct":${rate(targets)},
              "sl_first_60m":$stops,
              "sl_first_60m_pct":${rate(stops)},
              "time_exit_60m":$timeExits,
              "time_exit_60m_pct":${rate(timeExits)},
              "mean_stop_distance_pct":${if (n > 0) stopDistances.average() else 0.0},
              "median_stop_distance_pct":${median(stopDistances) ?: 0.0},
              "mean_net_pct":${if (n > 0) netValues.average() else 0.0},
              "median_net_pct":${median(netValues) ?: 0.0}
            }""".trimIndent()
        )

        println()
        println("SPLED v2.10 CURRENT APP 120D REPLAY")
        println("Engine signals: $engineSignals | visible top-7: $top7Visible | measured: $n")
        println("+0.30% before SL: $touch03/$n (${fmt(rate(touch03))}%)")
        println("+0.50% target before SL: $targets/$n (${fmt(rate(targets))}%)")
        println("SL first: $stops/$n (${fmt(rate(stops))}%) | 60m exit: $timeExits")
        println("Report: ${reportDir.absolutePath}")
        assertTrue("The replay completed but produced no measurable current-app signals", n > 0)
    }
}
