package com.spledtrading.app

import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File
import java.io.PrintWriter
import java.util.Locale
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/**
 * Runs the actual 2.9.19 technical signal and execution policies against downloaded
 * Binance USDⓈ-M candles. No synthetic OHLC bars are generated.
 *
 * Historical bid/ask, OI, funding, liquidation and L2 snapshots are not provided by
 * Binance's public kline endpoint. The replay therefore uses a disclosed 0.02% spread
 * assumption, the production 0.05% base slippage per side, and zero historical funding.
 */
class LiveHistoricalReplayTest {
    private data class Instrument(
        val symbol: String,
        val quoteVolume: Double,
        val tickSize: Double,
        val oneMinute: List<OhlcCandle>,
        val fiveMinute: List<OhlcCandle>,
        val fifteenMinute: List<OhlcCandle>,
        val hourly: List<OhlcCandle>
    )

    private data class Candidate(
        val symbol: String,
        val sourceTimeMs: Long,
        val timeframeMinutes: Int,
        val plan: ShortTermMovementPlan,
        val baseBars: List<OhlcCandle>,
        val adjustedScore: Double,
        val rankingScore: Double
    )

    private data class ExecutablePlan(
        val signalEntryFill: Double,
        val stop: Double,
        val target: Double,
        val exitSlippageRate: Double,
        val expectedNetPct: Double,
        val netStopRiskPct: Double,
        val netRewardRisk: Double
    )

    private data class Position(
        val instrument: Instrument,
        val candidate: Candidate,
        val plan: ExecutablePlan,
        val entryIndex: Int,
        val entryOpenTimeMs: Long,
        val entryFill: Double,
        val quantity: Double,
        var maePct: Double = 0.0,
        var mfePct: Double = 0.0,
        var touchedGross030: Boolean = false,
        var firstMinuteCloseReturnPct: Double? = null,
        var firstMinuteMaePct: Double? = null,
        var firstMinuteMfePct: Double? = null,
        var secondMinuteCloseReturnPct: Double? = null,
        var secondMinuteMaePct: Double? = null,
        var secondMinuteMfePct: Double? = null
    )

    private data class ClosedTrade(
        val phase: String,
        val symbol: String,
        val side: String,
        val timeframeMinutes: Int,
        val setupType: String,
        val adjustedScore: Double,
        val rankingScore: Double,
        val netRewardRisk: Double,
        val firstMinuteCloseReturnPct: Double?,
        val firstMinuteMaePct: Double?,
        val firstMinuteMfePct: Double?,
        val secondMinuteCloseReturnPct: Double?,
        val secondMinuteMaePct: Double?,
        val secondMinuteMfePct: Double?,
        val signalTimeMs: Long,
        val entryTimeMs: Long,
        val exitTimeMs: Long,
        val entryFill: Double,
        val exitMarketPrice: Double,
        val stop: Double,
        val target: Double,
        val exitReason: String,
        val netPnlUsdt: Double,
        val netReturnPct: Double,
        val maePct: Double,
        val mfePct: Double,
        val targetHit: Boolean,
        val stopFirst: Boolean,
        val touchedGross030: Boolean
    )

    private data class RunResult(
        val phase: String,
        val trades: List<ClosedTrade>,
        val candidateCount: Int,
        val publishedCount: Int,
        val openedCount: Int,
        val blockedBySlots: Int,
        val blockedBySymbolBusy: Int,
        val maxConcurrentPositions: Int,
        val rejectedByExecutionPlan: Int,
        val rejectedByDriftOrFreshness: Int
    )

    private companion object {
        const val SPREAD_ASSUMPTION_PCT = 0.02
        const val MAX_HOLDING_MS = 60L * 60L * 1000L
        const val MAX_HOLDING_BARS = 60
        const val SLOT_EXPOSURE_USDT = 50_000.0
        const val STARTING_PAPER_WALLET_USDT = 350_000.0
        const val MAX_OPEN_POSITIONS = 5
        const val MAX_PUBLISHED_SIGNALS = 10
        const val MAX_ADVANCED_CONTEXT_SYMBOLS = 12
        const val FIVE_MINUTE_SCAN_SYMBOLS = 150
        const val ONE_MINUTE_SCAN_SYMBOLS = 100
        const val WARMUP_MINUTES = 30 * 60
    }

    @Test
    fun replayActual2919EngineAgainstBinanceUsdMHistory() {
        val replayRequired = System.getenv("SPLED_REQUIRE_HISTORICAL_REPLAY") == "true"
        val dataDirPath = System.getenv("SPLED_HISTORICAL_DIR").orEmpty()
        if (replayRequired) {
            assertTrue("SPLED_HISTORICAL_DIR must be set for the dedicated historical replay", dataDirPath.isNotBlank())
        } else {
            assumeTrue("Historical replay runs only in the dedicated historical workflow", dataDirPath.isNotBlank())
        }
        val candidates = listOf(
            File(dataDirPath),
            File("app/src/test/resources/historical-2.9.19"),
            File("src/test/resources/historical-2.9.19")
        ).distinct()
        val dataDir = candidates.firstOrNull {
            it.isDirectory && File(it, "universe.csv").isFile
        }
        if (replayRequired) {
            assertTrue(
                "Historical replay dataset not found. Checked: ${candidates.joinToString { it.absolutePath }}",
                dataDir != null
            )
        } else {
            assumeTrue("Historical replay dataset unavailable outside the dedicated workflow", dataDir != null)
        }
        val resolvedDataDir = dataDir!!

        val universeFile = File(resolvedDataDir, "universe.csv")
        assertTrue("Binance universe metadata missing", universeFile.isFile)
        val universe = universeFile.readLines().drop(1).mapNotNull { line ->
            val fields = line.split(",")
            if (fields.size < 3) null else runCatching {
                Triple(fields[0], fields[1].toDouble(), fields[2].toDouble())
            }.getOrNull()
        }
        assertTrue("Need at least 100 downloaded eligible contracts", universe.size >= 100)

        val instruments = universe.mapNotNull { (symbol, volume, tick) ->
            val one = readBars(File(resolvedDataDir, "$symbol-1m.csv"))
            val five = readBars(File(resolvedDataDir, "$symbol-5m.csv"))
            if (one.size < 2_000 || five.size < 300) return@mapNotNull null
            Instrument(
                symbol = symbol,
                quoteVolume = volume,
                tickSize = tick,
                oneMinute = one,
                fiveMinute = five,
                fifteenMinute = aggregate(one, 15),
                hourly = aggregate(one, 60)
            )
        }.sortedByDescending { it.quoteVolume }

        assertTrue("Need at least 100 complete 1m/5m symbol histories", instruments.size >= 100)
        val bySymbol = instruments.associateBy { it.symbol }
        val btc = bySymbol["BTCUSDT"] ?: throw AssertionError("BTCUSDT history missing")
        val eth = bySymbol["ETHUSDT"] ?: throw AssertionError("ETHUSDT history missing")

        // Match the app's one-minute universe cap: first 100 turnover-ranked symbols.
        val oneMinuteSymbols = instruments.take(ONE_MINUTE_SCAN_SYMBOLS).map { it.symbol }.toSet()
        val timeline = btc.oneMinute.map { it.closeTimeMs }
        assertTrue("Insufficient common benchmark history", timeline.size > WARMUP_MINUTES + 1_000)

        // Warm up 1h context for 30 completed hourly candles. The final 60-minute holding window plus its expiry candle are
        // reserved so every opened position can reach its full maximum holding window.
        val usableStart = WARMUP_MINUTES
        val usableEnd = timeline.lastIndex - MAX_HOLDING_BARS - 3
        assertTrue("Not enough data after warm-up", usableEnd - usableStart > 1_000)
        val splitIndex = usableStart + ((usableEnd - usableStart + 1) * 0.70).toInt()
        // A/B comparison uses exactly the same symbols, timestamps, costs, portfolio
        // constraints and execution model. The only difference is whether context is a
        // hard direction veto or ranking-only, as in the earlier engine.
        val baselineTrainingRun = simulate(
            phase = "BASELINE_EARLIER_70_PERCENT",
            timeline = timeline,
            startIndex = usableStart,
            endIndex = splitIndex - 1,
            instruments = instruments,
            bySymbol = bySymbol,
            btc = btc,
            eth = eth,
            oneMinuteSymbols = oneMinuteSymbols,
            enforceDirectionConfirmation = false
        )
        val baselineHoldoutRun = simulate(
            phase = "BASELINE_UNTOUCHED_30_PERCENT",
            timeline = timeline,
            startIndex = splitIndex,
            endIndex = usableEnd,
            instruments = instruments,
            bySymbol = bySymbol,
            btc = btc,
            eth = eth,
            oneMinuteSymbols = oneMinuteSymbols,
            enforceDirectionConfirmation = false
        )
        val gatedTrainingRun = simulate(
            phase = "DIRECTION_GATE_EARLIER_70_PERCENT",
            timeline = timeline,
            startIndex = usableStart,
            endIndex = splitIndex - 1,
            instruments = instruments,
            bySymbol = bySymbol,
            btc = btc,
            eth = eth,
            oneMinuteSymbols = oneMinuteSymbols,
            enforceDirectionConfirmation = true
        )
        val gatedHoldoutRun = simulate(
            phase = "DIRECTION_GATE_UNTOUCHED_30_PERCENT",
            timeline = timeline,
            startIndex = splitIndex,
            endIndex = usableEnd,
            instruments = instruments,
            bySymbol = bySymbol,
            btc = btc,
            eth = eth,
            oneMinuteSymbols = oneMinuteSymbols,
            enforceDirectionConfirmation = true
        )
        val baselineTrades = baselineTrainingRun.trades + baselineHoldoutRun.trades
        val gatedTrades = gatedTrainingRun.trades + gatedHoldoutRun.trades
        val reportDir = File("build/reports/spled-2.9.19-1000-trade")
        reportDir.mkdirs()
        writeTradesCsv(File(reportDir, "trades.csv"), gatedTrades)
        writeTradesCsv(File(reportDir, "trades-baseline.csv"), baselineTrades)
        writeComparisonSummary(
            File(reportDir, "summary.md"),
            baselineTrainingRun, baselineHoldoutRun, gatedTrainingRun, gatedHoldoutRun,
            instruments.size, timeline[usableStart], timeline[usableEnd], timeline[splitIndex]
        )
        writeSummary(
            File(reportDir, "summary-baseline.md"), instruments, btc, eth,
            baselineTrainingRun, baselineHoldoutRun, baselineTrades,
            timeline[usableStart], timeline[usableEnd], timeline[splitIndex],
            "Baseline · context ranking only"
        )
        writeSummary(
            File(reportDir, "summary-gated.md"), instruments, btc, eth,
            gatedTrainingRun, gatedHoldoutRun, gatedTrades,
            timeline[usableStart], timeline[usableEnd], timeline[splitIndex],
            "Direction gate · hard confirmation required"
        )

        println("SPLED PAIRED A/B REPLAY: baseline=${baselineTrades.size}, directionGate=${gatedTrades.size}")
        println("BASELINE P&L=${baselineTrades.sumOf { it.netPnlUsdt }}; GATE P&L=${gatedTrades.sumOf { it.netPnlUsdt }}")
        println("REPORT: ${File(reportDir, "summary.md").absolutePath}")
        println("SPLED PAIRED A/B SUMMARY BEGIN")
        println(File(reportDir, "summary.md").readText())
        println("SPLED PAIRED A/B SUMMARY END")
        assertTrue(
            "Baseline sample has only ${baselineTrades.size} trades; need >= 1,000 on this exact dataset.",
            baselineTrades.size >= 1_000
        )
        assertTrue(
            "Direction-gated sample has only ${gatedTrades.size} trades; need >= 1,000 on this exact dataset.",
            gatedTrades.size >= 1_000
        )
        assertTrue("Baseline untouched holdout must contain at least 100 trades", baselineHoldoutRun.trades.size >= 100)
        assertTrue("Direction-gated untouched holdout must contain at least 100 trades", gatedHoldoutRun.trades.size >= 100)
    }

    private fun simulate(
        phase: String,
        timeline: List<Long>,
        startIndex: Int,
        endIndex: Int,
        instruments: List<Instrument>,
        bySymbol: Map<String, Instrument>,
        btc: Instrument,
        eth: Instrument,
        oneMinuteSymbols: Set<String>,
        enforceDirectionConfirmation: Boolean
    ): RunResult {
        val open = mutableListOf<Position>()
        val closed = mutableListOf<ClosedTrade>()
        var candidateCount = 0
        var publishedCount = 0
        var openedCount = 0
        var blockedBySlots = 0
        var blockedBySymbolBusy = 0
        var maxConcurrent = 0
        var rejectedPlan = 0
        var rejectedDrift = 0

        // Do not open positions in the final 61 bars of a segment; still process any
        // positions opened earlier in the segment until the segment's end.
        val signalEndIndex = endIndex - MAX_HOLDING_BARS - 1
        for (timelineIndex in startIndex..endIndex) {
            val time = timeline[timelineIndex]

            // First process the currently closed one-minute bar for all open positions.
            val exited = mutableListOf<Position>()
            for (position in open) {
                val barIndex = exactIndex(position.instrument.oneMinute, time) ?: continue
                if (barIndex < position.entryIndex) continue
                val bar = position.instrument.oneMinute[barIndex]
                val barsHeld = barIndex - position.entryIndex + 1
                val side = position.candidate.plan.side
                // Binance 1m closeTime is openTime + 59,999ms. At the first bar
                // open at/after 60 minutes, expire at that open and exclude its
                // subsequent high/low from trade excursion and target statistics.
                val barOpenTimeMs = bar.closeTimeMs - 59_999L
                val holdingLimitReachedAtOpen =
                    barOpenTimeMs - position.entryOpenTimeMs >= MAX_HOLDING_MS
                val measuredHigh = if (holdingLimitReachedAtOpen) bar.open else bar.high
                val measuredLow = if (holdingLimitReachedAtOpen) bar.open else bar.low
                val adverse = if (side == "LONG")
                    (position.entryFill - measuredLow) / position.entryFill * 100.0
                else (measuredHigh - position.entryFill) / position.entryFill * 100.0
                val favourable = if (side == "LONG")
                    (measuredHigh - position.entryFill) / position.entryFill * 100.0
                else (position.entryFill - measuredLow) / position.entryFill * 100.0
                position.maePct = max(position.maePct, max(0.0, adverse))
                position.mfePct = max(position.mfePct, max(0.0, favourable))
                val closeMove = if (side == "LONG")
                    (bar.close / position.entryFill - 1.0) * 100.0
                else (position.entryFill / bar.close - 1.0) * 100.0
                if (barsHeld == 1) {
                    position.firstMinuteCloseReturnPct = closeMove
                    position.firstMinuteMaePct = max(0.0, adverse)
                    position.firstMinuteMfePct = max(0.0, favourable)
                } else if (barsHeld == 2) {
                    position.secondMinuteCloseReturnPct = closeMove
                    position.secondMinuteMaePct = max(0.0, position.maePct)
                    position.secondMinuteMfePct = max(0.0, position.mfePct)
                }
                if (favourable >= 0.30) position.touchedGross030 = true

                val gapStop = if (side == "LONG") bar.open <= position.plan.stop
                    else bar.open >= position.plan.stop
                val gapTarget = if (side == "LONG") bar.open >= position.plan.target
                    else bar.open <= position.plan.target
                val hitStop = !holdingLimitReachedAtOpen && if (side == "LONG")
                    bar.low <= position.plan.stop else bar.high >= position.plan.stop
                val hitTarget = !holdingLimitReachedAtOpen && if (side == "LONG")
                    bar.high >= position.plan.target else bar.low <= position.plan.target

                val exit = when {
                    gapStop || (hitStop && hitTarget) ->
                        Triple(if (gapStop) bar.open else position.plan.stop, "STOP", false)
                    gapTarget || hitTarget ->
                        Triple(if (gapTarget) bar.open else position.plan.target, "TARGET", true)
                    holdingLimitReachedAtOpen ->
                        Triple(bar.open, "MAX_HOLD_60M", false)
                    else -> null
                } ?: continue

                val economics = ExecutionEconomicsPolicy.estimate(
                    ExecutionEconomicsInput(
                        side = side,
                        entryFillPrice = position.entryFill,
                        exitMarketPrice = exit.first,
                        quantity = position.quantity,
                        feeRatePerSide = NetProfitPolicy.FEE_PER_SIDE_RATE,
                        exitSlippageRate = position.plan.exitSlippageRate,
                        fundingPnlUsdt = 0.0
                    )
                ) ?: continue
                closed += ClosedTrade(
                    phase = phase,
                    symbol = position.instrument.symbol,
                    side = side,
                    timeframeMinutes = position.candidate.timeframeMinutes,
                    setupType = position.candidate.plan.setupType.name,
                    adjustedScore = position.candidate.adjustedScore,
                    rankingScore = position.candidate.rankingScore,
                    netRewardRisk = position.plan.netRewardRisk,
                    firstMinuteCloseReturnPct = position.firstMinuteCloseReturnPct,
                    firstMinuteMaePct = position.firstMinuteMaePct,
                    firstMinuteMfePct = position.firstMinuteMfePct,
                    secondMinuteCloseReturnPct = position.secondMinuteCloseReturnPct,
                    secondMinuteMaePct = position.secondMinuteMaePct,
                    secondMinuteMfePct = position.secondMinuteMfePct,
                    signalTimeMs = position.candidate.sourceTimeMs,
                    entryTimeMs = position.entryOpenTimeMs,
                    exitTimeMs = if (exit.second == "MAX_HOLD_60M") barOpenTimeMs else bar.closeTimeMs,
                    entryFill = position.entryFill,
                    exitMarketPrice = exit.first,
                    stop = position.plan.stop,
                    target = position.plan.target,
                    exitReason = exit.second,
                    netPnlUsdt = economics.netPnlUsdt,
                    netReturnPct = economics.netReturnPct,
                    maePct = position.maePct,
                    mfePct = position.mfePct,
                    targetHit = exit.third,
                    stopFirst = exit.second == "STOP",
                    touchedGross030 = position.touchedGross030
                )
                exited += position
            }
            open.removeAll(exited)

            if (timelineIndex > signalEndIndex) continue
            val rawCandidates = buildCandidates(time, instruments, bySymbol, btc, eth, oneMinuteSymbols)
            if (rawCandidates.isEmpty()) continue
            candidateCount += rawCandidates.size

            // Match MainActivity: one candidate per symbol, add advanced context only to
            // the top 12 preliminary candidates, then publish at most the top 10.
            val preliminary = rawCandidates.groupBy { it.symbol }
                .values.mapNotNull { group -> group.maxByOrNull { it.rankingScore } }
                .sortedByDescending { it.rankingScore }
            val advanced = preliminary.take(MAX_ADVANCED_CONTEXT_SYMBOLS).mapNotNull { candidate ->
                val pair = bySymbol[candidate.symbol]!!
                val baseBenchmark = if (candidate.timeframeMinutes == 1) btc.oneMinute else btc.fiveMinute
                val ethBase = if (candidate.timeframeMinutes == 1) eth.oneMinute else eth.fiveMinute
                val baseIndex = if (candidate.timeframeMinutes == 1)
                    exactIndex(pair.oneMinute, time) ?: -1 else exactIndex(pair.fiveMinute, time) ?: -1
                val btcIndex = indexAtOrBefore(baseBenchmark, time)
                val ethIndex = indexAtOrBefore(ethBase, time)
                val fifteenIndex = indexAtOrBefore(pair.fifteenMinute, time)
                val hourlyIndex = indexAtOrBefore(pair.hourly, time)
                val context = AdvancedMarketIntelligence.evaluate(
                    side = candidate.plan.side,
                    baseTimeframeBars = candidate.baseBars,
                    fifteenMinuteBars = window(pair.fifteenMinute, fifteenIndex, 80),
                    oneHourBars = window(pair.hourly, hourlyIndex, 80),
                    btcBaseTimeframeBars = window(baseBenchmark, btcIndex, 99),
                    baseTimeframeMinutes = candidate.timeframeMinutes,
                    btcBaseTimeframeMinutes = candidate.timeframeMinutes,
                    openInterestChangePct = null,
                    orderBook = null,
                    orderFlow = null,
                    positioningSnapshot = null,
                    ethBaseTimeframeBars = window(ethBase, ethIndex, 99)
                )
                if (enforceDirectionConfirmation && !context.directionConfirmed) return@mapNotNull null
                val score = (candidate.adjustedScore + context.scoreAdjustment).coerceIn(0.0, 98.0)
                candidate.copy(
                    adjustedScore = score,
                    rankingScore = rankingScore(candidate.plan, score)
                )
            }
            val ranked = advanced.sortedByDescending { it.rankingScore }

            val verified = mutableListOf<Pair<Candidate, ExecutablePlan>>()
            for (candidate in ranked) {
                val pair = bySymbol[candidate.symbol] ?: continue
                val currentIndex = exactIndex(pair.oneMinute, time) ?: continue
                val nextIndex = currentIndex + 1
                if (nextIndex >= pair.oneMinute.lastIndex) continue
                val nextBar = pair.oneMinute[nextIndex]
                val plan = executablePlan(candidate, pair.tickSize, nextBar.open)
                if (plan == null) {
                    rejectedPlan++
                    continue
                }
                val nowMs = nextBar.closeTimeMs - 60_000L + 1L
                val signalFresh = SignalFreshnessPolicy.isFreshForTimeframe(
                    candidate.sourceTimeMs, nowMs, candidate.timeframeMinutes
                )
                val driftLimit = SignalFreshnessPolicy.maxEntryDriftPctForTimeframe(
                    candidate.timeframeMinutes, candidate.plan.targetGrossPct
                )
                val live = nextBar.open
                val halfSpreadRate = SPREAD_ASSUMPTION_PCT / 200.0
                val entryQuote = if (candidate.plan.side == "LONG")
                    live * (1.0 + halfSpreadRate) else live * (1.0 - halfSpreadRate)
                val liveDriftOk = SignalFreshnessPolicy.isEntryDriftAcceptable(
                    candidate.plan.entry, live, driftLimit
                )
                val quoteDriftOk = SignalFreshnessPolicy.isEntryDriftAcceptable(
                    candidate.plan.entry, entryQuote, driftLimit
                )
                val insideOriginalPlan = SignalFreshnessPolicy.isPriceInsidePlan(
                    candidate.plan.side, live, candidate.plan.stop, candidate.plan.target
                ) && SignalFreshnessPolicy.isPriceInsidePlan(
                    candidate.plan.side, live, candidate.plan.stop, candidate.plan.target
                )
                val directionIntact = WrongWayTradeGuard.liveDirectionIntact(
                    candidate.plan.side, candidate.plan.entry, live, live, entryQuote
                )
                if (!signalFresh || !liveDriftOk || !quoteDriftOk || !insideOriginalPlan || !directionIntact) {
                    rejectedDrift++
                    continue
                }
                verified += candidate to plan
            }
            val published = verified.sortedByDescending { it.first.rankingScore }
                .take(MAX_PUBLISHED_SIGNALS)
            publishedCount += published.size

            // Paper engine constraints: max five concurrent positions and 50,000 USDT
            // notional per slot. The 350,000 USDT wallet is unchanged.
            for ((candidate, plan) in published) {
                if (open.size >= MAX_OPEN_POSITIONS) {
                    blockedBySlots++
                    break
                }
                if (open.any { it.instrument.symbol == candidate.symbol }) {
                    blockedBySymbolBusy++
                    continue
                }
                val pair = bySymbol[candidate.symbol] ?: continue
                val currentIndex = exactIndex(pair.oneMinute, time) ?: continue
                val entryIndex = currentIndex + 1
                if (entryIndex >= pair.oneMinute.lastIndex) continue
                val nextBar = pair.oneMinute[entryIndex]
                val side = candidate.plan.side
                val entryFill = plan.signalEntryFill
                if (!entryFill.isFinite() || entryFill <= 0.0) continue
                val stopValid = if (side == "LONG") plan.stop < entryFill else plan.stop > entryFill
                val targetValid = if (side == "LONG") plan.target > entryFill else plan.target < entryFill
                if (!stopValid || !targetValid) continue
                val quantity = SLOT_EXPOSURE_USDT / entryFill
                val entryOpenTime = nextBar.closeTimeMs - 60_000L + 1L
                open += Position(
                    instrument = pair,
                    candidate = candidate,
                    plan = plan,
                    entryIndex = entryIndex,
                    entryOpenTimeMs = entryOpenTime,
                    entryFill = entryFill,
                    quantity = quantity
                )
                openedCount++
                maxConcurrent = max(maxConcurrent, open.size)
            }
        }

        return RunResult(
            phase = phase,
            trades = closed,
            candidateCount = candidateCount,
            publishedCount = publishedCount,
            openedCount = openedCount,
            blockedBySlots = blockedBySlots,
            blockedBySymbolBusy = blockedBySymbolBusy,
            maxConcurrentPositions = maxConcurrent,
            rejectedByExecutionPlan = rejectedPlan,
            rejectedByDriftOrFreshness = rejectedDrift
        )
    }

    private fun buildCandidates(
        time: Long,
        instruments: List<Instrument>,
        bySymbol: Map<String, Instrument>,
        btc: Instrument,
        eth: Instrument,
        oneMinuteSymbols: Set<String>
    ): List<Candidate> {
        val btc5Index = indexAtOrBefore(btc.fiveMinute, time)
        val btc5Bars = window(btc.fiveMinute, btc5Index, 80)
        val regime = when {
            btc5Bars.size < 30 -> "UNKNOWN"
            ema(btc5Bars.map { it.close }, 8) > ema(btc5Bars.map { it.close }, 21) * 1.0002 -> "BULL"
            ema(btc5Bars.map { it.close }, 8) < ema(btc5Bars.map { it.close }, 21) * 0.9998 -> "BEAR"
            else -> "SIDEWAYS"
        }
        val candidates = mutableListOf<Candidate>()
        val isFiveMinuteClose = (time + 1L) % 300_000L == 0L

        for (pair in instruments) {
            val oneIndex = exactIndex(pair.oneMinute, time)
            val fiveIndex = exactIndex(pair.fiveMinute, time)
            val fiveBars = if (fiveIndex != null) window(pair.fiveMinute, fiveIndex, 99)
                else window(pair.fiveMinute, indexAtOrBefore(pair.fiveMinute, time), 99)

            if (isFiveMinuteClose && fiveIndex != null && fiveBars.size >= 30 &&
                isContiguous(fiveBars, 300_000L)
            ) {
                val plan = ShortTermMovementIntelligence.analyze(
                    fiveBars, SPREAD_ASSUMPTION_PCT, 5, {}, null
                )
                if (plan != null) {
                    candidates += candidate(pair, time, 5, plan, fiveBars, regime)
                }
            }

            if (pair.symbol in oneMinuteSymbols && oneIndex != null) {
                val oneBars = window(pair.oneMinute, oneIndex, 99)
                if (oneBars.size >= 30 && isContiguous(oneBars, 60_000L) &&
                    fiveBars.size >= 25 && isContiguous(fiveBars, 300_000L)
                ) {
                    val plan = ShortTermMovementIntelligence.analyze(
                        oneBars, SPREAD_ASSUMPTION_PCT, 1, {}, null
                    )
                    if (plan != null &&
                        OpportunityRankingPolicy.isFiveMinuteTrendAligned(fiveBars, plan.side)
                    ) {
                        candidates += candidate(pair, time, 1, plan, oneBars, regime)
                    }
                }
            }
        }
        return candidates
    }

    private fun candidate(
        pair: Instrument,
        time: Long,
        timeframe: Int,
        plan: ShortTermMovementPlan,
        baseBars: List<OhlcCandle>,
        btcRegime: String
    ): Candidate {
        val headwind = (btcRegime == "BULL" && plan.side == "SHORT") ||
            (btcRegime == "BEAR" && plan.side == "LONG")
        val tailwind = (btcRegime == "BULL" && plan.side == "LONG") ||
            (btcRegime == "BEAR" && plan.side == "SHORT")
        val adjustedScore = (plan.score + (if (tailwind) 2.0 else 0.0) -
            (if (headwind) 3.0 else 0.0)).coerceIn(0.0, 98.0)
        return Candidate(
            symbol = pair.symbol,
            sourceTimeMs = time,
            timeframeMinutes = timeframe,
            plan = plan,
            baseBars = baseBars,
            adjustedScore = adjustedScore,
            rankingScore = rankingScore(plan, adjustedScore)
        )
    }

    private fun rankingScore(plan: ShortTermMovementPlan, score: Double): Double {
        val cost = NetProfitPolicy.estimatedRoundTripCostPct(SPREAD_ASSUMPTION_PCT)
            ?: NetProfitPolicy.ROUND_TRIP_FEE_PCT
        val preliminaryNetRisk = plan.expectedNetPct /
            (plan.stopPct + cost).coerceAtLeast(0.05)
        return OpportunityRankingPolicy.rankScore(
            score, preliminaryNetRisk, plan.expectedNetPct,
            SPREAD_ASSUMPTION_PCT, plan.estimatedMinutesToTarget
        )
    }

    /** Faithful historical equivalent of ExecutableTradePlanPolicy.build(). */
    private fun executablePlan(candidate: Candidate, tickSize: Double, marketPriceAtEntry: Double): ExecutablePlan? {
        val signal = candidate.plan
        val side = signal.side
        val exitSlip = NetProfitPolicy.effectiveSlippageRate(SPREAD_ASSUMPTION_PCT) ?: return null
        val halfSpread = SPREAD_ASSUMPTION_PCT / 200.0
        if (!marketPriceAtEntry.isFinite() || marketPriceAtEntry <= 0.0) return null
        // The executable plan is repriced from the next-bar executable market quote,
        // matching the live path's fresh bid/ask snapshot rather than stale signal close.
        val quoteSide = if (side == "LONG") marketPriceAtEntry * (1.0 + halfSpread)
            else marketPriceAtEntry * (1.0 - halfSpread)
        val entry = if (side == "LONG")
            quoteSide * (1.0 + NetProfitPolicy.BASE_SLIPPAGE_PER_SIDE_RATE)
        else quoteSide * (1.0 - NetProfitPolicy.BASE_SLIPPAGE_PER_SIDE_RATE)
        val stop = ExecutionEconomicsPolicy.roundPrice(
            signal.stop, tickSize, side == "SHORT"
        ) ?: return null
        if (if (side == "LONG") stop >= entry else stop <= entry) return null
        val stopFill = if (side == "LONG") stop * (1.0 - exitSlip)
            else stop * (1.0 + exitSlip)
        val stopRisk = if (side == "LONG")
            ((entry - stopFill) / entry +
                NetProfitPolicy.FEE_PER_SIDE_RATE +
                (stopFill / entry) * NetProfitPolicy.FEE_PER_SIDE_RATE) * 100.0
        else ((stopFill - entry) / entry +
            NetProfitPolicy.FEE_PER_SIDE_RATE +
            (stopFill / entry) * NetProfitPolicy.FEE_PER_SIDE_RATE) * 100.0
        if (!stopRisk.isFinite() || stopRisk <= 0.0) return null

        val stretch = NetProfitPolicy.marketPriceForNetTarget(
            side, entry, NetProfitPolicy.STRETCH_NET_PROFIT_PCT,
            NetProfitPolicy.FEE_PER_SIDE_RATE, exitSlip
        ) ?: return null
        val floor = NetProfitPolicy.marketPriceForNetTarget(
            side, entry, NetProfitPolicy.MIN_NET_PROFIT_PCT,
            NetProfitPolicy.FEE_PER_SIDE_RATE, exitSlip
        ) ?: return null
        fun inside(price: Double): Boolean =
            if (side == "LONG") price <= signal.target else price >= signal.target
        val rawTarget = when {
            inside(stretch) -> stretch
            inside(floor) -> floor
            else -> return null
        }
        val target = ExecutionEconomicsPolicy.roundPrice(
            rawTarget, tickSize, side == "LONG"
        ) ?: return null
        if (!inside(target)) return null
        val netAtTarget = NetProfitPolicy.netReturnPct(
            side, entry, target, NetProfitPolicy.FEE_PER_SIDE_RATE, exitSlip
        ) ?: return null
        if (netAtTarget + 1e-9 < NetProfitPolicy.ABSOLUTE_MIN_NET_PROFIT_PCT) return null
        val stopPct = abs(entry - stop) / entry * 100.0
        val targetGrossPct = abs(target / entry - 1.0) * 100.0
        val netRewardRisk = netAtTarget / stopRisk
        if (!stopPct.isFinite() || stopPct !in 0.05..0.80) return null
        if (!stopRisk.isFinite() || stopRisk > 1.00) return null
        if (!netRewardRisk.isFinite() || netRewardRisk < 1.30) return null
        if (!targetGrossPct.isFinite() ||
            targetGrossPct > signal.targetGrossPct + 0.03
        ) return null
        return ExecutablePlan(
            signalEntryFill = entry,
            stop = stop,
            target = target,
            exitSlippageRate = exitSlip,
            expectedNetPct = netAtTarget,
            netStopRiskPct = stopRisk,
            netRewardRisk = netRewardRisk
        )
    }

    /** Stream CSV rows so a full 14-day file is never duplicated in memory. */
    private fun readBars(file: File): List<OhlcCandle> {
        if (!file.isFile) return emptyList()
        val result = ArrayList<OhlcCandle>()
        file.bufferedReader().use { reader ->
            reader.readLine() // header
            while (true) {
                val line = reader.readLine() ?: break
                val c1 = line.indexOf(',')
                if (c1 <= 0) continue
                val c2 = line.indexOf(',', c1 + 1)
                val c3 = line.indexOf(',', c2 + 1)
                val c4 = line.indexOf(',', c3 + 1)
                val c5 = line.indexOf(',', c4 + 1)
                val c6 = line.indexOf(',', c5 + 1)
                if (c2 < 0 || c3 < 0 || c4 < 0 || c5 < 0 || c6 < 0) continue
                runCatching {
                    OhlcCandle(
                        open = line.substring(c1 + 1, c2).toDouble(),
                        high = line.substring(c2 + 1, c3).toDouble(),
                        low = line.substring(c3 + 1, c4).toDouble(),
                        close = line.substring(c4 + 1, c5).toDouble(),
                        volume = line.substring(c5 + 1, c6).toDouble(),
                        takerBuyVolume = line.substring(c6 + 1).toDouble(),
                        closeTimeMs = line.substring(0, c1).toLong()
                    )
                }.onSuccess(result::add)
            }
        }
        return result
    }

    /** Aggregate OHLCV in one pass; avoids the high-allocation groupBy/list-of-lists path. */
    private fun aggregate(input: List<OhlcCandle>, minutes: Int): List<OhlcCandle> {
        val bucketMs = minutes * 60_000L
        val output = ArrayList<OhlcCandle>(input.size / minutes + 2)
        var activeBucket = Long.MIN_VALUE
        var open = 0.0
        var high = Double.NEGATIVE_INFINITY
        var low = Double.POSITIVE_INFINITY
        var close = 0.0
        var volume = 0.0
        var takerBuyVolume = 0.0
        var hasTakerBuyVolume = false
        var closeTimeMs = 0L

        fun flushBucket() {
            if (activeBucket == Long.MIN_VALUE) return
            output += OhlcCandle(
                open = open,
                high = high,
                low = low,
                close = close,
                volume = volume,
                takerBuyVolume = takerBuyVolume.takeIf { hasTakerBuyVolume },
                closeTimeMs = closeTimeMs
            )
        }

        for (bar in input) {
            // Binance 1m close time is open time + 59,999ms; group on the UTC open-time boundary.
            val bucket = (bar.closeTimeMs - 59_999L) / bucketMs
            if (bucket != activeBucket) {
                flushBucket()
                activeBucket = bucket
                open = bar.open
                high = bar.high
                low = bar.low
                close = bar.close
                volume = bar.volume
                takerBuyVolume = bar.takerBuyVolume ?: 0.0
                hasTakerBuyVolume = bar.takerBuyVolume != null
                closeTimeMs = bar.closeTimeMs
            } else {
                high = max(high, bar.high)
                low = min(low, bar.low)
                close = bar.close
                volume += bar.volume
                bar.takerBuyVolume?.let {
                    takerBuyVolume += it
                    hasTakerBuyVolume = true
                }
                closeTimeMs = bar.closeTimeMs
            }
        }
        flushBucket()
        return output
    }

    private fun isContiguous(bars: List<OhlcCandle>, intervalMs: Long): Boolean =
        bars.size >= 2 && bars.takeLast(30).zipWithNext()
            .all { (left, right) -> right.closeTimeMs - left.closeTimeMs == intervalMs }

    private fun window(bars: List<OhlcCandle>, endIndex: Int, count: Int): List<OhlcCandle> {
        if (endIndex < 0 || endIndex >= bars.size) return emptyList()
        return bars.subList(max(0, endIndex - count + 1), endIndex + 1)
    }

    /** Return the exact candle index at this UTC close time without per-symbol HashMaps. */
    private fun exactIndex(bars: List<OhlcCandle>, time: Long): Int? {
        val index = indexAtOrBefore(bars, time)
        return index.takeIf { it >= 0 && bars[it].closeTimeMs == time }
    }

    private fun indexAtOrBefore(bars: List<OhlcCandle>, time: Long): Int {
        var low = 0
        var high = bars.lastIndex
        var result = -1
        while (low <= high) {
            val mid = (low + high) ushr 1
            if (bars[mid].closeTimeMs <= time) {
                result = mid
                low = mid + 1
            } else {
                high = mid - 1
            }
        }
        return result
    }

    private fun ema(values: List<Double>, period: Int): Double {
        if (values.size < period) return Double.NaN
        val multiplier = 2.0 / (period + 1.0)
        var value = values.take(period).average()
        for (i in period until values.size) {
            value = values[i] * multiplier + value * (1.0 - multiplier)
        }
        return value
    }

    private fun writeTradesCsv(file: File, trades: List<ClosedTrade>) {
        PrintWriter(file).use { out ->
            out.println("phase,symbol,side,timeframeMinutes,setupType,adjustedScore,rankingScore,netRewardRisk,firstMinuteCloseReturnPct,firstMinuteMaePct,firstMinuteMfePct,secondMinuteCloseReturnPct,secondMinuteMaePct,secondMinuteMfePct,signalTimeMs,entryTimeMs,exitTimeMs,entryFill,exitMarketPrice,stop,target,exitReason,netPnlUsdt,netReturnPct,maePct,mfePct,targetHit,stopFirst,touchedGross030")
            for (t in trades.sortedBy { it.exitTimeMs }) {
                out.println(listOf(
                    t.phase, t.symbol, t.side, t.timeframeMinutes, t.setupType,
                    fmt(t.adjustedScore), fmt(t.rankingScore), fmt(t.netRewardRisk),
                    nullableFmt(t.firstMinuteCloseReturnPct), nullableFmt(t.firstMinuteMaePct),
                    nullableFmt(t.firstMinuteMfePct), nullableFmt(t.secondMinuteCloseReturnPct),
                    nullableFmt(t.secondMinuteMaePct), nullableFmt(t.secondMinuteMfePct),
                    t.signalTimeMs, t.entryTimeMs, t.exitTimeMs, fmt(t.entryFill), fmt(t.exitMarketPrice),
                    fmt(t.stop), fmt(t.target), t.exitReason, fmt(t.netPnlUsdt),
                    fmt(t.netReturnPct), fmt(t.maePct), fmt(t.mfePct),
                    t.targetHit, t.stopFirst, t.touchedGross030
                ).joinToString(","))
            }
        }
    }

    private fun writeComparisonSummary(
        file: File,
        baselineEarlier: RunResult,
        baselineHoldout: RunResult,
        gatedEarlier: RunResult,
        gatedHoldout: RunResult,
        symbolCount: Int,
        startTime: Long,
        endTime: Long,
        holdoutStart: Long
    ) {
        val report = buildString {
            appendLine("# SPLED paired A/B replay · identical data and execution assumptions")
            appendLine()
            appendLine("- Universe: $symbolCount current top-turnover eligible USDT perpetuals.")
            appendLine("- Window UTC: ${utc(startTime)} to ${utc(endTime)}.")
            appendLine("- Chronological holdout begins: ${utc(holdoutStart)}.")
            appendLine("- Baseline: advanced context ranks candidates but does not hard-veto on direction confirmation.")
            appendLine("- Direction gate: requires independent context confirmation and rejects missing/contradictory evidence.")
            appendLine("- Both variants use identical Binance candles, fee, spread, slippage, portfolio slots and maximum holding time.")
            appendLine()
            appendLine("| Metric | Baseline train | Gate train | Baseline holdout | Gate holdout |")
            appendLine("|---|---:|---:|---:|---:|")
            val bt = stats(baselineEarlier.trades)
            val gt = stats(gatedEarlier.trades)
            val bh = stats(baselineHoldout.trades)
            val gh = stats(gatedHoldout.trades)
            fun metric(label: String, a: String, b: String, c: String, d: String) {
                appendLine("| $label | $a | $b | $c | $d |")
            }
            metric("Closed trades", bt.count.toString(), gt.count.toString(), bh.count.toString(), gh.count.toString())
            metric("Target hit rate", pct(bt.targetRate), pct(gt.targetRate), pct(bh.targetRate), pct(gh.targetRate))
            metric("Gross +0.30% touch", pct(bt.touch030Rate), pct(gt.touch030Rate), pct(bh.touch030Rate), pct(gh.touch030Rate))
            metric("Net win rate", pct(bt.netWinRate), pct(gt.netWinRate), pct(bh.netWinRate), pct(gh.netWinRate))
            metric("Net P&L (USDT)", money(bt.netPnl), money(gt.netPnl), money(bh.netPnl), money(gh.netPnl))
            metric("Profit factor", number(bt.profitFactor), number(gt.profitFactor), number(bh.profitFactor), number(gh.profitFactor))
            metric("Average net return / trade", pct(bt.averageNetPct), pct(gt.averageNetPct), pct(bh.averageNetPct), pct(gh.averageNetPct))
            metric("Max drawdown", pct(bt.maxDrawdownPct), pct(gt.maxDrawdownPct), pct(bh.maxDrawdownPct), pct(gh.maxDrawdownPct))
            metric("Average MAE", pct(bt.averageMae), pct(gt.averageMae), pct(bh.averageMae), pct(gh.averageMae))
            metric("Average MFE", pct(bt.averageMfe), pct(gt.averageMfe), pct(bh.averageMfe), pct(gh.averageMfe))
            appendLine()
            appendLine("Interpretation rule: direction gate is an improvement only if untouched holdout net expectancy/PF improves without collapsing trade count.")
            appendLine("Separate ledgers: trades-baseline.csv and trades.csv (direction gate). Both include setup type, scores and minute-one/minute-two movement.")
        }
        file.writeText(report)
    }

    private fun writeSummary(
        file: File,
        instruments: List<Instrument>,
        btc: Instrument,
        eth: Instrument,
        earlier: RunResult,
        holdout: RunResult,
        allTrades: List<ClosedTrade>,
        startTime: Long,
        endTime: Long,
        holdoutStart: Long,
        strategyLabel: String
    ) {
        val text = buildString {
            appendLine("# SPLED paired replay — $strategyLabel")
            appendLine()
            appendLine("- Strategy engine: actual 2.9.19 `ShortTermMovementIntelligence`, `OpportunityRankingPolicy`, `AdvancedMarketIntelligence`, `SignalFreshnessPolicy`, `WrongWayTradeGuard`, `NetProfitPolicy` and `ExecutionEconomicsPolicy`.")
            appendLine("- Historical source: Binance USDⓈ-M Futures 1m and 5m OHLCV klines; no synthetic candles.")
            appendLine("- Sample window UTC: ${utc(startTime)} to ${utc(endTime)}.")
            appendLine("- Symbols: ${instruments.size} current top-turnover eligible USDT perpetuals; 5m scan sample=${instruments.size}, 1m scan sample=${min(instruments.size, ONE_MINUTE_SCAN_SYMBOLS)}.")
            appendLine("- Chronological split: earlier 70% ends before ${utc(holdoutStart)}; later 30% is the untouched holdout.")
            appendLine("- Paper portfolio constraints: wallet 350,000 USDT; 50,000 USDT per slot; maximum five concurrent positions.")
            appendLine("- Maximum holding time: 15 minutes; 1m OHLC replay; if one candle crosses both stop and target, stop is counted first.")
            appendLine("- Fee: 0.0375% per side (0.075% round trip).")
            appendLine("- Spread assumption: 0.02% full spread; production base slippage 0.05% per side plus half-spread, so modelled slippage is 0.06% per side.")
            appendLine("- Tick-size approximation: 1e-8 decimal quantum. Historical exchangeInfo PRICE_FILTER tick sizes are not present in the kline archive, so exact exchange tick rounding cannot be replayed.")
            appendLine("- Funding P&L is set to zero; historical funding events are not in this kline dataset.")
            appendLine()
            appendLine("## Results")
            appendLine()
            appendLine("| Metric | Earlier 70% | Untouched 30% | Combined |")
            appendLine("|---|---:|---:|---:|")
            val earlierStats = stats(earlier.trades)
            val holdoutStats = stats(holdout.trades)
            val totalStats = stats(allTrades)
            appendMetric(this, "Closed trades", earlierStats.count.toString(), holdoutStats.count.toString(), totalStats.count.toString())
            appendMetric(this, "Target hit rate", pct(earlierStats.targetRate), pct(holdoutStats.targetRate), pct(totalStats.targetRate))
            appendMetric(this, "Gross +0.30% touch", pct(earlierStats.touch030Rate), pct(holdoutStats.touch030Rate), pct(totalStats.touch030Rate))
            appendMetric(this, "Net win rate", pct(earlierStats.netWinRate), pct(holdoutStats.netWinRate), pct(totalStats.netWinRate))
            appendMetric(this, "Net P&L (USDT)", money(earlierStats.netPnl), money(holdoutStats.netPnl), money(totalStats.netPnl))
            appendMetric(this, "Profit factor", number(earlierStats.profitFactor), number(holdoutStats.profitFactor), number(totalStats.profitFactor))
            appendMetric(this, "SL-first trades", earlierStats.stopFirst.toString(), holdoutStats.stopFirst.toString(), totalStats.stopFirst.toString())
            appendMetric(this, "15m time exits", earlierStats.maxHold.toString(), holdoutStats.maxHold.toString(), totalStats.maxHold.toString())
            appendMetric(this, "Average net return / trade", pct(earlierStats.averageNetPct), pct(holdoutStats.averageNetPct), pct(totalStats.averageNetPct))
            appendMetric(this, "Closed-trade max drawdown", pct(earlierStats.maxDrawdownPct), pct(holdoutStats.maxDrawdownPct), pct(totalStats.maxDrawdownPct))
            appendMetric(this, "Average MAE", pct(earlierStats.averageMae), pct(holdoutStats.averageMae), pct(totalStats.averageMae))
            appendMetric(this, "Average MFE", pct(earlierStats.averageMfe), pct(holdoutStats.averageMfe), pct(totalStats.averageMfe))
            appendLine()
            appendLine("## Execution funnel")
            appendLine()
            appendLine("| Counter | Earlier 70% | Untouched 30% |")
            appendLine("|---|---:|---:|")
            appendLine("| Raw timeframe candidates | ${earlier.candidateCount} | ${holdout.candidateCount} |")
            appendLine("| Published top-10 candidates | ${earlier.publishedCount} | ${holdout.publishedCount} |")
            appendLine("| Opened paper positions | ${earlier.openedCount} | ${holdout.openedCount} |")
            appendLine("| Blocked by five slots | ${earlier.blockedBySlots} | ${holdout.blockedBySlots} |")
            appendLine("| Blocked because symbol already open | ${earlier.blockedBySymbolBusy} | ${holdout.blockedBySymbolBusy} |")
            appendLine("| Rejected by fee/SL/target/RR execution checks | ${earlier.rejectedByExecutionPlan} | ${holdout.rejectedByExecutionPlan} |")
            appendLine("| Rejected by freshness/drift/plan-direction checks | ${earlier.rejectedByDriftOrFreshness} | ${holdout.rejectedByDriftOrFreshness} |")
            appendLine("| Maximum concurrent positions observed | ${earlier.maxConcurrentPositions} | ${holdout.maxConcurrentPositions} |")
            appendLine()
            appendLine("## Side breakdown")
            appendLine()
            appendLine("| Sample | Side | Trades | Net wins | Net win rate | Net P&L USDT |")
            appendLine("|---|---|---:|---:|---:|---:|")
            for ((label, trades) in listOf("Earlier 70%" to earlier.trades, "Untouched 30%" to holdout.trades, "Combined" to allTrades)) {
                for (side in listOf("LONG", "SHORT")) {
                    val sideTrades = trades.filter { it.side == side }
                    val wins = sideTrades.count { it.netPnlUsdt > 0.0 }
                    val pnl = sideTrades.sumOf { it.netPnlUsdt }
                    appendLine("| $label | $side | ${sideTrades.size} | $wins | ${pct(if (sideTrades.isEmpty()) null else wins.toDouble() / sideTrades.size * 100.0)} | ${money(pnl)} |")
                }
            }
            appendLine()
            appendLine("## Data and interpretation limits")
            appendLine()
            appendLine("1. The current 24h quote-volume ranking chooses the sample universe. Historical point-in-time contract membership and historical volume ranking are not reconstructed; this introduces survivorship/universe-selection bias.")
            appendLine("2. Binance public klines do not contain historical bid/ask depth. A fixed 0.02% spread assumption is used for both signal construction and slippage; real fills can be worse or better.")
            appendLine("3. Historical OI, global long/short account ratio, funding snapshots, liquidation stream, L2 order book and recorded order-flow snapshots are unavailable in this kline replay. Those advanced-context inputs are neutral/missing, not fabricated.")
            appendLine("4. The 1m and 5m technical signal engine, BTC regime adjustment, 1m-with-5m trend alignment, top-12 advanced OHLCV context ranking, top-10 published-signal limit, fee-aware execution plan, stop/target checks, drift/wrong-way guard, five paper slots and 15-minute exit are replayed. Live premium freshness and exchange order acceptance cannot be reconstructed historically.")
            appendLine("5. Funding P&L is zero. Partial fills, queue position, latency, liquidation margin events and exchange outages are not modelled.")
            appendLine("6. The archive does not include historical exchange PRICE_FILTER tickSize values; a 1e-8 decimal quantum is used. This is not exact exchange tick-size simulation.")
            appendLine("6. The untouched holdout is a chronological later slice; the fixed strategy settings were not tuned on it.")
            appendLine()
            appendLine("Raw trade ledger: `trades.csv`.")
        }
        file.writeText(text)
    }

    private data class Stats(
        val count: Int,
        val targetRate: Double?,
        val touch030Rate: Double?,
        val netWinRate: Double?,
        val netPnl: Double,
        val profitFactor: Double?,
        val stopFirst: Int,
        val maxHold: Int,
        val averageNetPct: Double?,
        val maxDrawdownPct: Double?,
        val averageMae: Double?,
        val averageMfe: Double?
    )

    private fun stats(trades: List<ClosedTrade>): Stats {
        val wins = trades.filter { it.netPnlUsdt > 0.0 }
        val losses = trades.filter { it.netPnlUsdt < 0.0 }
        val grossProfit = wins.sumOf { it.netPnlUsdt }
        val grossLoss = losses.sumOf { -it.netPnlUsdt }
        var equity = STARTING_PAPER_WALLET_USDT
        var peak = equity
        var drawdown = 0.0
        for (trade in trades.sortedBy { it.exitTimeMs }) {
            equity += trade.netPnlUsdt
            peak = max(peak, equity)
            if (peak > 0.0) drawdown = max(drawdown, (peak - equity) / peak * 100.0)
        }
        return Stats(
            count = trades.size,
            targetRate = if (trades.isEmpty()) null else trades.count { it.targetHit }.toDouble() / trades.size * 100.0,
            touch030Rate = if (trades.isEmpty()) null else trades.count { it.touchedGross030 }.toDouble() / trades.size * 100.0,
            netWinRate = if (trades.isEmpty()) null else wins.size.toDouble() / trades.size * 100.0,
            netPnl = trades.sumOf { it.netPnlUsdt },
            profitFactor = if (grossLoss > 1e-9) grossProfit / grossLoss else null,
            stopFirst = trades.count { it.stopFirst },
            maxHold = trades.count { it.exitReason == "MAX_HOLD_60M" },
            averageNetPct = trades.map { it.netReturnPct }.average().takeIf { trades.isNotEmpty() },
            maxDrawdownPct = if (trades.isEmpty()) null else drawdown,
            averageMae = trades.map { it.maePct }.average().takeIf { trades.isNotEmpty() },
            averageMfe = trades.map { it.mfePct }.average().takeIf { trades.isNotEmpty() }
        )
    }

    private fun appendMetric(out: StringBuilder, label: String, a: String, b: String, total: String) {
        out.appendLine("| $label | $a | $b | $total |")
    }

    private fun pct(value: Double?): String = value?.let { String.format(Locale.US, "%.3f%%", it) } ?: "n/a"
    private fun number(value: Double?): String = value?.let { String.format(Locale.US, "%.3f", it) } ?: "n/a"
    private fun money(value: Double): String = String.format(Locale.US, "%.2f", value)
    private fun fmt(value: Double): String = String.format(Locale.US, "%.10f", value)
    private fun nullableFmt(value: Double?): String =
        value?.takeIf { it.isFinite() }?.let(::fmt) ?: ""
    private fun utc(time: Long): String = java.time.Instant.ofEpochMilli(time).toString()

    private fun appendLine(builder: StringBuilder, value: String = "") {
        builder.append(value).append('\n')
    }
}
