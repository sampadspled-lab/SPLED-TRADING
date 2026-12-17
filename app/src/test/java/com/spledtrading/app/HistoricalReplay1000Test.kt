package com.spledtrading.app

import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File
import java.io.FileInputStream
import java.time.Instant
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.zip.GZIPInputStream
import kotlin.math.abs
import kotlin.math.max

class HistoricalReplay1000Test {
    companion object {
        private const val BAR_MS = 180_000L
        private const val SPREAD_PCT = 0.02
        private const val HORIZON_BARS = 5
        private const val MAX_TRADES = 1_000
        private const val CAPITAL_INR = 350_000.0
        private const val NOTIONAL_INR = 50_000.0
        private const val MAX_POSITIONS = 5
        private const val SINGLE_RISK = CAPITAL_INR * 0.005
        private const val TOTAL_RISK = CAPITAL_INR * 0.02
    }

    private data class Bar(val time: Long, val candle: OhlcCandle)
    private data class Candidate(val symbol: String, val plan: ShortTermMovementPlan, val time: Long)
    private data class Verified(val candidate: Candidate, val entry: Double, val target: Double, val slip: Double, val risk: Double)
    private data class Position(
        val v: Verified,
        var held: Int = 0,
        var mfe: Double = 0.0,
        var mae: Double = 0.0,
        var clean030: Boolean = false,
        var ambiguous030: Boolean = false
    )
    private data class Trade(
        val symbol: String, val side: String, val opened: Long, val closed: Long,
        val entry: Double, val target: Double, val stop: Double, val exit: Double,
        val reason: String, val held: Int, val mfe: Double, val mae: Double,
        val touch030: Boolean, val clean030: Boolean, val ambiguous030: Boolean,
        val netPct: Double, val pnl: Double
    )

    @Test
    fun replayCurrentSignalEngineOnBinanceHistory() {
        val dir = System.getenv("SPLED_REPLAY_DIR")?.let(::File)
        assumeTrue("Only the dedicated historical workflow supplies replay candles", dir != null && dir.isDirectory)
        val files = dir!!.listFiles()?.filter { it.isFile && it.name.endsWith(".csv.gz") }?.sortedBy { it.name }.orEmpty()
        assertTrue("No compressed candle files found", files.isNotEmpty())

        val data = linkedMapOf<String, List<Bar>>()
        files.forEach { file ->
            val symbol = file.name.removeSuffix(".csv.gz").uppercase(Locale.US)
            val bars = readBars(file)
            if (bars.size > 120) data[symbol] = bars
        }
        assertTrue("BTCUSDT benchmark missing", data.containsKey("BTCUSDT"))
        assertTrue("Need at least 25 symbols; got " + data.size, data.size >= 25)

        val events = HashMap<Long, MutableList<Candidate>>()
        var rawSignals = 0
        data.forEach { (symbol, rows) ->
            for (i in 99 until rows.size - HORIZON_BARS) {
                val signal = rows[i]
                val entryBar = rows[i + 1]
                val entryTime = signal.time + BAR_MS
                if (entryBar.time != entryTime) continue
                val history = rows.subList(i - 99, i + 1).map { it.candle }
                val plan = ShortTermMovementIntelligence.analyze(history, SPREAD_PCT) ?: continue
                events.getOrPut(entryTime) { mutableListOf() }.add(Candidate(symbol, plan, entryTime))
                rawSignals++
            }
        }

        val symbols = data.keys.toList()
        val cursors = symbols.associateWith { 0 }.toMutableMap()
        val positions = mutableListOf<Position>()
        val trades = mutableListOf<Trade>()
        var verifiedCount = 0
        var sameBarStopFirst = 0
        val timeline = data.getValue("BTCUSDT").map { it.time }

        for (time in timeline) {
            if (trades.size >= MAX_TRADES) break
            val current = HashMap<String, Bar>()
            symbols.forEach { symbol ->
                val rows = data.getValue(symbol)
                var i = cursors[symbol] ?: 0
                while (i < rows.size && rows[i].time < time) i++
                cursors[symbol] = i
                if (i < rows.size && rows[i].time == time) current[symbol] = rows[i]
            }

            positions.toList().forEach { position ->
                val bar = current[position.v.candidate.symbol] ?: return@forEach
                val closed = advance(position, bar)
                if (closed != null) {
                    if (closed.reason == "STOP_BOTH_TOUCHED_STOP_FIRST") sameBarStopFirst++
                    if (trades.size < MAX_TRADES) trades.add(closed)
                    positions.remove(position)
                }
            }

            val raw = events[time].orEmpty()
            if (raw.isEmpty() || trades.size >= MAX_TRADES) continue
            val ordered = raw.sortedWith(
                compareBy<Candidate> {
                    FastTargetPriorityPolicy.targetEffortRatio(it.plan.targetGrossPct, it.plan.expectedGrossMovePct)
                        ?: Double.POSITIVE_INFINITY
                }.thenByDescending { it.plan.score }
            )
            val verified = mutableListOf<Verified>()
            for (candidate in ordered) {
                val bar = current[candidate.symbol] ?: continue
                val v = verify(candidate, bar.candle, time) ?: continue
                verified.add(v)
                if (verified.size >= 10) break
            }
            verifiedCount += verified.size

            val used = positions.map { it.v.candidate.symbol }.toMutableSet()
            val openedNow = mutableListOf<Position>()
            for (v in verified) {
                if (positions.size >= MAX_POSITIONS || trades.size >= MAX_TRADES) break
                if (v.candidate.plan.score < 60.0 || v.candidate.symbol in used) continue
                val existingRisk = positions.sumOf { it.v.risk }
                if (v.risk > SINGLE_RISK || existingRisk + v.risk > TOTAL_RISK) continue
                val p = Position(v)
                positions.add(p)
                openedNow.add(p)
                used.add(v.candidate.symbol)
            }

            // Entry is at this 3m bar open; its high/low are included in the outcome.
            openedNow.forEach { p ->
                val bar = current[p.v.candidate.symbol] ?: return@forEach
                val closed = advance(p, bar)
                if (closed != null) {
                    if (closed.reason == "STOP_BOTH_TOUCHED_STOP_FIRST") sameBarStopFirst++
                    if (trades.size < MAX_TRADES) trades.add(closed)
                    positions.remove(p)
                }
            }
        }

        val out = File("build/replay-results").apply { mkdirs() }
        writeTrades(File(out, "trade-details.csv"), trades)
        val report = summary(data, rawSignals, verifiedCount, trades, sameBarStopFirst)
        File(out, "summary.md").writeText(report, Charsets.UTF_8)
        println(report)
        assertTrue("No completed historical trades were produced", trades.isNotEmpty())
    }

    private fun readBars(file: File): List<Bar> {
        val result = ArrayList<Bar>()
        GZIPInputStream(FileInputStream(file)).bufferedReader(Charsets.UTF_8).useLines { lines ->
            lines.drop(1).forEach { line ->
                val x = line.split(',')
                if (x.size < 7) return@forEach
                runCatching {
                    result.add(Bar(x[0].toLong(), OhlcCandle(
                        x[1].toDouble(), x[2].toDouble(), x[3].toDouble(),
                        x[4].toDouble(), x[5].toDouble(), x[6].toDouble()
                    )))
                }
            }
        }
        return result.sortedBy { it.time }
    }

    private fun verify(candidate: Candidate, bar: OhlcCandle, time: Long): Verified? {
        val p = candidate.plan
        val mid = bar.open
        if (!mid.isFinite() || mid <= 0.0) return null
        val halfSpread = SPREAD_PCT / 200.0
        val quote = BestBidAskQuote(mid * (1.0 - halfSpread), mid * (1.0 + halfSpread), time)
        val executable = quote.entryQuotePrice(p.side) ?: return null
        if (!SignalFreshnessPolicy.isEntryDriftAcceptable(p.entry, mid) ||
            !SignalFreshnessPolicy.isEntryDriftAcceptable(p.entry, executable)) return null
        if (!WrongWayTradeGuard.liveDirectionIntact(p.side, p.entry, mid, mid, executable)) return null

        val entry = quote.estimatedEntryFillPrice(p.side, NetProfitPolicy.BASE_SLIPPAGE_PER_SIDE_RATE) ?: return null
        val slip = NetProfitPolicy.effectiveSlippageRate(SPREAD_PCT) ?: return null
        val target = NetProfitPolicy.marketPriceForNetTarget(
            p.side, entry, p.expectedNetPct, NetProfitPolicy.FEE_PER_SIDE_RATE, slip
        ) ?: return null
        if (!SignalFreshnessPolicy.isPriceInsidePlan(p.side, mid, p.stop, target)) return null
        val netAtTarget = NetProfitPolicy.netReturnPct(
            p.side, entry, target, NetProfitPolicy.FEE_PER_SIDE_RATE, slip
        ) ?: return null
        if (netAtTarget + 1e-9 < NetProfitPolicy.MIN_ACTIONABLE_NET_TARGET_PCT) return null

        val stopPct = abs(entry - p.stop) / entry * 100.0
        val stopCorrectSide = if (p.side == "LONG") p.stop < entry else p.stop > entry
        val stopExit = if (p.side == "LONG") p.stop * (1.0 - slip) else p.stop * (1.0 + slip)
        val grossStop = if (p.side == "LONG") (entry - stopExit) / entry * 100.0 else (stopExit - entry) / entry * 100.0
        val stopFee = (NetProfitPolicy.FEE_PER_SIDE_RATE + (stopExit / entry) * NetProfitPolicy.FEE_PER_SIDE_RATE) * 100.0
        val stopRiskPct = grossStop + stopFee
        if (!stopCorrectSide || stopPct !in 0.05..0.80 || !stopRiskPct.isFinite() || stopRiskPct <= 0.0 || stopRiskPct > 1.0) return null
        return Verified(candidate, entry, target, slip, NOTIONAL_INR * stopRiskPct / 100.0)
    }

    private fun advance(position: Position, bar: Bar): Trade? {
        val v = position.v
        val p = v.candidate.plan
        val c = bar.candle
        val long = p.side == "LONG"
        if (long) {
            position.mfe = max(position.mfe, (c.high / v.entry - 1.0) * 100.0)
            position.mae = max(position.mae, (v.entry - c.low) / v.entry * 100.0)
        } else {
            position.mfe = max(position.mfe, (1.0 - c.low / v.entry) * 100.0)
            position.mae = max(position.mae, (c.high / v.entry - 1.0) * 100.0)
        }
        val stopHit = if (long) c.low <= p.stop else c.high >= p.stop
        val targetHit = if (long) c.high >= v.target else c.low <= v.target
        if (position.mfe >= 0.30) {
            if (stopHit && !position.clean030) position.ambiguous030 = true
            else position.clean030 = true
        }
        position.held++
        var exit: Double? = null
        var reason: String? = null
        if (long) {
            when {
                c.open <= p.stop -> { exit = c.open; reason = "STOP_GAP" }
                c.open >= v.target -> { exit = c.open; reason = "TARGET_GAP" }
                stopHit && targetHit -> { exit = p.stop; reason = "STOP_BOTH_TOUCHED_STOP_FIRST" }
                stopHit -> { exit = p.stop; reason = "STOP" }
                targetHit -> { exit = v.target; reason = "TARGET" }
            }
        } else {
            when {
                c.open >= p.stop -> { exit = c.open; reason = "STOP_GAP" }
                c.open <= v.target -> { exit = c.open; reason = "TARGET_GAP" }
                stopHit && targetHit -> { exit = p.stop; reason = "STOP_BOTH_TOUCHED_STOP_FIRST" }
                stopHit -> { exit = p.stop; reason = "STOP" }
                targetHit -> { exit = v.target; reason = "TARGET" }
            }
        }
        if (exit == null && position.held >= HORIZON_BARS) {
            exit = c.close
            reason = "TIMEOUT_15M"
        }
        if (exit == null || reason == null) return null
        val net = NetProfitPolicy.netReturnPct(
            p.side, v.entry, exit, NetProfitPolicy.FEE_PER_SIDE_RATE, v.slip
        ) ?: return null
        return Trade(
            v.candidate.symbol, p.side, v.candidate.time, bar.time + BAR_MS,
            v.entry, v.target, p.stop, exit, reason, position.held,
            position.mfe, position.mae, position.mfe >= 0.30, position.clean030,
            position.ambiguous030, net, NOTIONAL_INR * net / 100.0
        )
    }

    private fun writeTrades(file: File, rows: List<Trade>) {
        file.bufferedWriter(Charsets.UTF_8).use { out ->
            out.appendLine("trade_no,symbol,side,opened_utc,closed_utc,entry,target,stop,exit,reason,bars_held,hold_minutes,max_favourable_gross_pct,max_adverse_gross_pct,touched_gross_0_30,clean_touch_0_30,ambiguous_touch_0_30,net_return_pct,net_pnl_inr")
            rows.forEachIndexed { i, t ->
                out.appendLine(listOf(
                    (i + 1).toString(), t.symbol, t.side, iso(t.opened), iso(t.closed),
                    f(t.entry), f(t.target), f(t.stop), f(t.exit), t.reason,
                    t.held.toString(), (t.held * 3).toString(), f(t.mfe), f(t.mae),
                    t.touch030.toString(), t.clean030.toString(), t.ambiguous030.toString(),
                    f(t.netPct), f(t.pnl)
                ).joinToString(","))
            }
        }
    }

    private fun summary(
        data: Map<String, List<Bar>>, raw: Int, verified: Int, rows: List<Trade>, sameBar: Int
    ): String {
        val wins = rows.count { it.netPct > 0.0 }
        val losses = rows.count { it.netPct < 0.0 }
        val target = rows.count { it.reason.startsWith("TARGET") }
        val stop = rows.count { it.reason.startsWith("STOP") }
        val timeout = rows.count { it.reason == "TIMEOUT_15M" }
        val touch = rows.count { it.touch030 }
        val clean = rows.count { it.clean030 }
        val ambiguous = rows.count { it.ambiguous030 }
        val grossProfit = rows.filter { it.pnl > 0.0 }.sumOf { it.pnl }
        val grossLoss = rows.filter { it.pnl < 0.0 }.sumOf { -it.pnl }
        val net = rows.sumOf { it.pnl }
        val avg = rows.map { it.netPct }.average().takeIf { it.isFinite() } ?: 0.0
        var equity = CAPITAL_INR
        var peak = equity
        var dd = 0.0
        rows.forEach { equity += it.pnl; peak = max(peak, equity); if (peak > 0.0) dd = max(dd, (peak - equity) / peak * 100.0) }
        fun pct(n: Int, d: Int) = if (d == 0) "n/a" else f(n * 100.0 / d) + "%"
        fun side(s: String): String {
            val x = rows.filter { it.side == s }
            return "| " + s + " | " + x.size + " | " + pct(x.count { it.netPct > 0.0 }, x.size) +
                " | " + pct(x.count { it.reason.startsWith("TARGET") }, x.size) +
                " | " + pct(x.count { it.reason.startsWith("STOP") }, x.size) +
                " | " + pct(x.count { it.touch030 }, x.size) + " | " + f(x.sumOf { it.pnl }) + " |"
        }
        return buildString {
            appendLine("# SPLED 2.9.15 — 1,000-trade historical replay")
            appendLine()
            appendLine("- Source: current branch 2.9.10-time-and-freshness-audit; app 2.9.15.")
            appendLine("- Production signal: ShortTermMovementIntelligence.analyze on 100 completed 3m bars; no simplified EMA/RSI proxy.")
            appendLine("- Binance USD-M public historical klines; symbols downloaded: " + data.size + "; raw engine candidates: " + raw + "; verified candidate rows: " + verified + ".")
            appendLine("- Completed trades: **" + rows.size + " / 1,000**.")
            appendLine("- Costs: current app fee 0.0375% each side (0.075% round-trip), base entry slippage 0.05% each side, effective exit slippage uses spread.")
            appendLine("- Historical spread is not available from klines: assumed 0.02%. Entry uses next 3m candle open as mid, plus production bid/ask and residual slippage logic.")
            appendLine("- Simulated risk: ₹3,50,000 starting paper capital, ₹50,000 notional per slot, max 5 positions, 0.5% single / 2% aggregate capital risk.")
            appendLine("- 15m research horizon: 5 x 3m bars from entry; if no stop/target hit, exit at fifth bar close. Same candle stop+target touch = stop first; gap-through exits at candle open.")
            appendLine("- Ranking uses production FastTargetPriorityPolicy; historical OI/depth and exact 15m/1h/BTC advanced ranking snapshots are omitted because past snapshots are unavailable.")
            appendLine()
            appendLine("## Overall")
            appendLine()
            appendLine("| Metric | Result |")
            appendLine("|---|---:|")
            appendLine("| Net wins | " + wins + " (" + pct(wins, rows.size) + ") |")
            appendLine("| Net losses | " + losses + " (" + pct(losses, rows.size) + ") |")
            appendLine("| Target hit first | " + target + " (" + pct(target, rows.size) + ") |")
            appendLine("| Stop hit first | " + stop + " (" + pct(stop, rows.size) + ") |")
            appendLine("| Neither by 15m | " + timeout + " (" + pct(timeout, rows.size) + ") |")
            appendLine("| Favourable gross move >= 0.30% | " + touch + " (" + pct(touch, rows.size) + ") |")
            appendLine("| Clean >=0.30% touch | " + clean + " (" + pct(clean, rows.size) + ") |")
            appendLine("| Ambiguous >=0.30% with stop same candle | " + ambiguous + " |")
            appendLine("| Same-candle stop-first exits | " + sameBar + " |")
            appendLine("| Average net return per trade | " + f(avg) + "% |")
            appendLine("| Profit factor | " + (if (grossLoss > 1e-9) f(grossProfit / grossLoss) else "n/a") + " |")
            appendLine("| Net P&L at ₹50,000 notional per trade | ₹" + f(net) + " |")
            appendLine("| Closed-trade max drawdown from ₹3,50,000 | " + f(dd) + "% |")
            appendLine()
            appendLine("## LONG / SHORT")
            appendLine()
            appendLine("| Side | Trades | Net win rate | Target hit | Stop hit | >=0.30% gross touch | Net P&L (₹) |")
            appendLine("|---|---:|---:|---:|---:|---:|---:|")
            appendLine(side("LONG"))
            appendLine(side("SHORT"))
            appendLine()
            appendLine("## Caveats")
            appendLine()
            appendLine("This is a candle-level historical replay of the production core signal engine and production fee, slippage and risk formulas, not tick-by-tick live execution. OHLC cannot reveal the order of intrabar price touches, so stop-first is conservative. Historical spread is a 0.02% assumption, and mark prices, funding settlements, order-book depth and open-interest snapshots are not backfilled.")
            appendLine()
            appendLine("The downloader selects today's eligible/top-ranked perpetual universe, which introduces current-universe/survivorship bias. The 15-minute timeout is a research overlay: current app PaperExitPolicy closes on stop/target and does not currently enforce a 15-minute time exit.")
            appendLine()
            appendLine("This result is not a guarantee of future performance.")
        }
    }

    private fun f(x: Double) = String.format(Locale.US, "%.4f", x)
    private fun iso(ms: Long) = DateTimeFormatter.ISO_OFFSET_DATE_TIME.format(Instant.ofEpochMilli(ms).atOffset(ZoneOffset.UTC))
}