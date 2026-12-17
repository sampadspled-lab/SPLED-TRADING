package com.spledtrading.app

import java.io.File
import java.util.Locale
import java.util.zip.GZIPInputStream
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class HistoricalBacktest1000Test {
    private data class Bar(val t: Long, val c: OhlcCandle, val mo: Double, val mh: Double, val ml: Double, val mc: Double, val sp: Double)
    private data class Fund(val t: Long, val rate: Double, val mark: Double)
    private data class MinuteBar(
        val t: Long, val open: Double, val high: Double, val low: Double,
        val close: Double, val volume: Double
    )
    private data class HigherBar(val t: Long, val candle: OhlcCandle)
    private data class Series(
        val bars: List<Bar>, val candles: List<OhlcCandle>,
        val funds: List<Fund>, val minutes: List<MinuteBar>,
        val fifteenMinuteBars: List<HigherBar>, val oneHourBars: List<HigherBar>
    )
    private data class Candidate(
        val sym: String, val plan: ShortTermMovementPlan, val closeT: Long,
        val btcRegimeAdjustment: Double = 0.0,
        val btcRegimeAlignment: Double = 0.0,
        val minuteCheck: ShortHorizonConfirmation? = null,
        val targetEtaMinutes: Double? = null,
        val contextScoreAdjustment: Double = 0.0,
        val contextFeatures: Map<String, Double> = emptyMap()
    )
    private data class Signal(
        val sym: String, val side: String, val score: Double, val baseScore: Double,
        val entry: Double, val stop: Double, val grossTarget: Double, val netTarget: Double,
        val spread: Double, val entryIndex: Int, val entryTime: Long,
        val features: Map<String, Double>
    )
    private data class Position(
        val sym: String, val side: String, val score: Double, val entry: Double, val stop: Double,
        val target: Double, val grossTarget: Double, val spread: Double, val slip: Double,
        val opened: Long, val entryIndex: Int, val funds: List<Fund>, var fundIndex: Int,
        val features: Map<String, Double>,
        var fundingPnl: Double = 0.0, var fundingCount: Int = 0,
        var hit03: Boolean = false, var maxFav: Double = 0.0,
        var maxAdverse: Double = 0.0
    )
    private data class Closed(
        val sym: String, val side: String, val opened: Long, val closed: Long,
        val entry: Double, val exit: Double, val targetGross: Double, val gross: Double,
        val net: Double, val hit03: Boolean, val maxFav: Double, val funding: Double,
        val fundCount: Int, val maxAdverse: Double, val reason: String,
        val features: Map<String, Double>
    )

    private companion object {
        const val STEP = 180_000L
        const val WANTED = 1_000
        // Five concurrent slots mirror PaperEngine capacity; this is not a monetary risk cap.
        const val MAX_OPEN = 5
        const val MAX_ADVANCED_CONTEXT_CANDIDATES = 40
        const val NOTIONAL = 50_000.0
        const val MIN_03 = 0.30
        const val MAX_HOLD_MS = 15L * 60L * 1_000L
        val FEATURE_KEYS = listOf(
            "score", "btc_regime_adjustment", "btc_regime_alignment",
            "directional_votes", "atr3m_pct", "rsi7", "directional_rsi_slope",
            "directional_momentum3m_pct", "directional_ema_separation_pct", "relative_volume",
            "candle_body_fraction", "directional_close_location", "directional_vwap_distance_pct",
            "adx", "directional_di_gap", "directional_taker_ratio", "atr_expansion",
            "ema_stretch3m_pct", "directional_breakout", "structural_room_pct", "stop_pct",
            "target_gross_pct", "expected_move_pct", "capacity_to_target_ratio",
            "net_reward_risk", "spread_pct", "minute_momentum_pct", "minute_ema_stretch_pct",
            "minute_aligned_bars", "minute_atr_pct", "minute_directional_close_location",
            "minute_directional_ema_slope_pct", "estimated_target_eta_minutes",
            "context_score_adjustment", "advanced_ranked_score",
            "htf_15m_alignment", "htf_1h_alignment", "structure_event_alignment",
            "cvd_5_directional", "cvd_10_directional", "cvd_20_directional",
            "btc_relative_strength_directional_pct"
        )
    }

    @Test fun historicalReplay() {
        if (System.getProperty("spled.runHistoricalReplay") != "true") {
            println("Skipping the long 1,000-trade replay in the regular unit-test job.")
            return
        }
        val meta = readResource("/spled_2_9_16_dataset_metadata.json")
        val funds = readFunds()
        val minutes = readMinutes()
        val market = readMarket(funds, minutes)
        assertTrue("Need >=30 liquid symbols", market.size >= 30)
        val axis = market.values.first().bars
        assertTrue("Need >=10k 3m candles", axis.size >= 10_000)
        for ((sym, s) in market) {
            assertTrue("$sym row count mismatch", s.bars.size == axis.size)
            for (i in axis.indices) assertTrue("$sym time mismatch at $i", s.bars[i].t == axis[i].t)
        }
        for (i in 1 until axis.size) {
            assertEquals("3m market axis contains a gap at index $i", STEP, axis[i].t - axis[i - 1].t)
        }

        val symbols = market.keys.toList()
        val positions = mutableListOf<Position>()
        val done = mutableListOf<Closed>()
        val processed = mutableSetOf<String>()
        var entries = 0
        var scans = 0
        var rawCandidates = 0
        var verifiedCandidates = 0
        var rejectDrift = 0
        var rejectOneMinute = 0
        var rejectOneMinuteConfirmation = 0
        var rejectTargetEta = 0
        val oneMinuteRejectReasons = linkedMapOf<String, Int>()
        var rejectBeyondShortlist = 0
        var rejectCost = 0
        var rejectStructure = 0
        var rejectScore = 0
        var slotFull = 0

        for (i in axis.indices) {
            val survivors = mutableListOf<Position>()
            for (p in positions) {
                if (i < p.entryIndex) {
                    survivors += p
                    continue
                }
                val b = market.getValue(p.sym).bars[i]
                settle(p, b)
                val outcome = update(p, b)
                if (outcome == null) survivors += p else done += outcome
            }
            positions.clear()
            positions.addAll(survivors)
            // Stop opening trades early enough that every accepted entry can reach
            // its exact 15-minute maximum-hold boundary before the data ends.
            if (entries >= WANTED || i >= axis.lastIndex - 4) continue
            scans++

            // Mirror live scanner's BTC regime overlay using only the latest 80
            // completed BTC 3m bars available at this historical decision time.
            val btcThreeMinute = market["BTCUSDT"]?.candles
                ?.let { btc -> btc.subList(maxOf(0, i - 79), i + 1) }.orEmpty()
            val btcRegime = BtcMarketRegimePolicy.regime(btcThreeMinute)

            val candidates = mutableListOf<Candidate>()
            for (sym in symbols) {
                val s = market.getValue(sym)
                if (i < 29 || i + 1 >= s.bars.size) continue
                val bar = s.bars[i]
                val plan = ShortTermMovementIntelligence.analyze(
                    s.candles.subList(maxOf(0, i - 99), i + 1), bar.sp
                ) ?: continue
                val closeTime = bar.t + STEP - 1L
                if (!SignalFreshnessPolicy.isCandleClosed(closeTime, s.bars[i + 1].t + 501L)) continue
                candidates += Candidate(
                    sym, plan, closeTime,
                    btcRegimeAdjustment = BtcMarketRegimePolicy.scoreAdjustment(plan.side, btcRegime),
                    btcRegimeAlignment = BtcMarketRegimePolicy.directionalAlignment(plan.side, btcRegime)
                )
            }
            rawCandidates += candidates.size
            val preliminaryRanked = rankCandidates(candidates)

            // Match live scanner ordering: take the preliminary top 30 and perform
            // 1m direction/ETA confirmation BEFORE advanced-context ranking.
            val oneMinuteShortlist = preliminaryRanked.take(30)
            rejectBeyondShortlist += (preliminaryRanked.size - oneMinuteShortlist.size)
            val confirmedCandidates = mutableListOf<Candidate>()
            for (candidate in oneMinuteShortlist) {
                val series = market.getValue(candidate.sym)
                val sourceBar = series.bars[i]
                val lastClosedMinuteOpen = sourceBar.t + STEP - 60_000L
                val minuteContext = lastClosedMinuteCandles(series.minutes, lastClosedMinuteOpen)
                val minuteCheck = ShortHorizonConfirmationPolicy.assess(candidate.plan.side, minuteContext)
                val targetEtaMinutes = if (minuteCheck.accepted) {
                    ShortHorizonConfirmationPolicy.estimateMinutesToTarget(
                        candidate.plan.targetGrossPct, minuteCheck.signedMomentumPct
                    )
                } else null
                when {
                    !minuteCheck.accepted -> {
                        rejectOneMinute++
                        rejectOneMinuteConfirmation++
                        oneMinuteRejectReasons[minuteCheck.reason] =
                            (oneMinuteRejectReasons[minuteCheck.reason] ?: 0) + 1
                    }
                    targetEtaMinutes == null -> {
                        rejectOneMinute++
                        rejectTargetEta++
                        oneMinuteRejectReasons["target ETA unavailable"] =
                            (oneMinuteRejectReasons["target ETA unavailable"] ?: 0) + 1
                    }
                    targetEtaMinutes > ShortHorizonConfirmationPolicy.MAX_ESTIMATED_TARGET_MINUTES -> {
                        rejectOneMinute++
                        rejectTargetEta++
                        oneMinuteRejectReasons["target ETA above 12 minutes"] =
                            (oneMinuteRejectReasons["target ETA above 12 minutes"] ?: 0) + 1
                    }
                    else -> confirmedCandidates += candidate.copy(
                        minuteCheck = minuteCheck,
                        targetEtaMinutes = targetEtaMinutes
                    )
                }
            }

            // Live scanner now applies the advanced context to the survivors only.
            val contextCandidates = confirmedCandidates.take(MAX_ADVANCED_CONTEXT_CANDIDATES)
            val contextRanked = contextCandidates.map { candidate ->
                val series = market.getValue(candidate.sym)
                val throughTime = series.bars[i].t + STEP
                val threeMinute = series.candles.subList(maxOf(0, i - 99), i + 1)
                val fifteenMinute = completedHigherBars(
                    series.fifteenMinuteBars, throughTime, 5L * STEP
                )
                val oneHour = completedHigherBars(
                    series.oneHourBars, throughTime, 20L * STEP
                )
                val context = AdvancedMarketIntelligence.evaluate(
                    candidate.plan.side, threeMinute, fifteenMinute, oneHour,
                    btcThreeMinute, openInterestChangePct = null, orderBook = null
                )
                candidate.copy(
                    contextScoreAdjustment = context.scoreAdjustment,
                    contextFeatures = context.featureValues
                )
            }
            val enrichedBySymbol = contextRanked.associateBy { it.sym }
            val withContext = confirmedCandidates.map { enrichedBySymbol[it.sym] ?: it }
            val ranked = rankCandidates(withContext)

            val verified = mutableListOf<Signal>()
            for (c in ranked) {
                if (verified.size >= 10) break
                val p = c.plan
                val next = market.getValue(c.sym).bars[i + 1]
                val live = next.c.open
                val mark = next.mo
                val halfSpread = p.spreadPct / 200.0
                val quote = if (p.side == "LONG") live * (1.0 + halfSpread) else live * (1.0 - halfSpread)
                if (!SignalFreshnessPolicy.isFresh(c.closeT, next.t) ||
                    !SignalFreshnessPolicy.isEntryDriftAcceptable(p.entry, live) ||
                    !SignalFreshnessPolicy.isEntryDriftAcceptable(p.entry, quote) ||
                    !WrongWayTradeGuard.liveDirectionIntact(p.side, p.entry, live, mark, quote) ||
                    !SignalFreshnessPolicy.isPriceInsidePlan(p.side, live, p.stop, p.target) ||
                    !SignalFreshnessPolicy.isPriceInsidePlan(p.side, mark, p.stop, p.target)
                ) {
                    rejectDrift++
                    continue
                }
                val entry = if (p.side == "LONG") quote * (1.0 + NetProfitPolicy.BASE_SLIPPAGE_PER_SIDE_RATE)
                    else quote * (1.0 - NetProfitPolicy.BASE_SLIPPAGE_PER_SIDE_RATE)
                val slip = NetProfitPolicy.effectiveSlippageRate(p.spreadPct) ?: continue
                val target = if (p.side == "LONG") entry * (1.0 + p.targetGrossPct / 100.0)
                    else entry * (1.0 - p.targetGrossPct / 100.0)
                val netTarget = NetProfitPolicy.netReturnPct(
                    p.side, entry, target, NetProfitPolicy.FEE_PER_SIDE_RATE, slip
                ) ?: continue
                if (netTarget + 1e-9 < NetProfitPolicy.MIN_ACTIONABLE_NET_TARGET_PCT) {
                    rejectCost++
                    continue
                }
                val stopPct = kotlin.math.abs(entry - p.stop) / entry * 100.0
                val correct = if (p.side == "LONG") p.stop < entry else p.stop > entry
                val stopFill = if (p.side == "LONG") p.stop * (1.0 - slip) else p.stop * (1.0 + slip)
                val grossStopPct = if (p.side == "LONG") (entry - stopFill) / entry * 100.0
                    else (stopFill - entry) / entry * 100.0
                val feeStopPct = (NetProfitPolicy.FEE_PER_SIDE_RATE +
                    stopFill / entry * NetProfitPolicy.FEE_PER_SIDE_RATE) * 100.0
                val netStopPct = grossStopPct + feeStopPct
                val netRewardRisk = if (netStopPct > 0.0) netTarget / netStopPct else 0.0
                if (!correct || !stopPct.isFinite() || stopPct !in 0.05..0.80 ||
                    !netStopPct.isFinite() || netStopPct <= 0.0 || netStopPct > 1.0 ||
                    !netRewardRisk.isFinite() || netRewardRisk + 1e-9 < ShortTermMovementIntelligence.MIN_NET_REWARD_RISK ||
                    !SignalFreshnessPolicy.isPriceInsidePlan(p.side, live, p.stop, target) ||
                    !SignalFreshnessPolicy.isPriceInsidePlan(p.side, mark, p.stop, target)
                ) {
                    rejectStructure++
                    continue
                }
                val minute = c.minuteCheck ?: continue
                val eta = c.targetEtaMinutes ?: continue
                val rankedScore = (
                    p.score + c.btcRegimeAdjustment + c.contextScoreAdjustment
                ).coerceIn(0.0, 98.0)
                verified += Signal(
                    c.sym, p.side, rankedScore, p.score, entry, p.stop, p.targetGrossPct,
                    netTarget, p.spreadPct, i + 1, next.t,
                    entryFeatures(
                        p, minute, eta, c.btcRegimeAdjustment, c.btcRegimeAlignment,
                        c.contextScoreAdjustment, c.contextFeatures
                    )
                )
            }
            verifiedCandidates += verified.size

            val used = positions.map { it.sym }.toMutableSet()
            for (s in verified) {
                if (entries >= WANTED) break
                if (positions.size >= MAX_OPEN) {
                    slotFull++
                    break
                }
                val key = SignalFreshnessPolicy.signalKey(s.sym, s.entryTime - 1L) ?: continue
                // Production PaperEngine.enter() gates the original 3m baseScore,
                // while the context-adjusted score is used only to rank candidates.
                if (key in processed || s.baseScore < 60.0 || s.sym in used) {
                    rejectScore++
                    continue
                }
                val slip = NetProfitPolicy.effectiveSlippageRate(s.spread) ?: continue
                val target = NetProfitPolicy.marketPriceForNetTarget(
                    s.side, s.entry, s.netTarget, NetProfitPolicy.FEE_PER_SIDE_RATE, slip
                ) ?: continue
                // No fixed INR risk ceiling in this historical replay. The technical
                // stop above comes directly from ShortTermMovementIntelligence and is
                // still validated for direction, volatility geometry and net reward/risk.
                // NOTIONAL below is only the common P&L reporting basis, not a loss cap.
                val fundList = market.getValue(s.sym).funds
                positions += Position(
                    s.sym, s.side, s.score, s.entry, s.stop, target, s.grossTarget,
                    s.spread, slip, s.entryTime, s.entryIndex, fundList, lowerBound(fundList, s.entryTime),
                    s.features
                )
                used += s.sym
                processed += key
                entries++
            }
        }

        val unresolved = positions.toList()
        val targetHits = done.count { it.reason == "TARGET" }
        val stopFirst = done.count { it.reason == "STOP" }
        val timeExits = done.count { it.reason == "TIMEOUT_15M" }
        val profitLockExits = done.count { it.reason == "PROFIT_LOCK" }
        val gross03Hits = done.count { it.hit03 }
        val gross03OnMisses = done.count { it.reason == "STOP" && it.hit03 }
        val no03AfterStop = stopFirst - gross03OnMisses
        val totalNet = done.sumOf { it.net }
        val avgNet = done.map { it.net / NOTIONAL * 100.0 }.average().let { if (it.isFinite()) it else 0.0 }
        val up = done.filter { it.net > 0.0 }.sumOf { it.net }
        val down = done.filter { it.net < 0.0 }.sumOf { -it.net }
        val pf = if (down > 0.0) fmt(up / down) else "null"
        val targetRate = if (done.isNotEmpty()) pct(targetHits.toDouble() / done.size) else "0.0000"
        val gross03Rate = if (done.isNotEmpty()) pct(gross03Hits.toDouble() / done.size) else "0.0000"
        val missRate = if (stopFirst > 0) pct(gross03OnMisses.toDouble() / stopFirst) else "0.0000"
        val winRate = if (done.isNotEmpty()) pct(done.count { it.net > 0.0 }.toDouble() / done.size) else "0.0000"
        val avgTarget = done.map { it.targetGross }.average().let { if (it.isFinite()) it else 0.0 }
        val mae = done.map { it.maxAdverse }.sorted()
        val averageMae = mae.average().let { if (it.isFinite()) it else 0.0 }
        val medianMae = if (mae.isEmpty()) 0.0 else if (mae.size % 2 == 0)
            (mae[mae.size / 2 - 1] + mae[mae.size / 2]) / 2.0 else mae[mae.size / 2]
        val hold = done.map { (it.closed - it.opened).coerceAtLeast(0L) / 60_000.0 }.sorted()
        val medianHold = if (hold.isEmpty()) 0.0 else if (hold.size % 2 == 0) {
            (hold[hold.size / 2 - 1] + hold[hold.size / 2]) / 2.0
        } else hold[hold.size / 2]
        val maximumHold = hold.maxOrNull() ?: 0.0
        val averageWinInr = done.filter { it.net > 0.0 }.map { it.net }.average()
            .let { if (it.isFinite()) it else 0.0 }
        val averageLossInr = done.filter { it.net < 0.0 }.map { -it.net }.average()
            .let { if (it.isFinite()) it else 0.0 }
        fun sideSummary(sideTrades: List<Closed>): String {
            val sideWins = sideTrades.count { it.net > 0.0 }
            val sidePositive = sideTrades.filter { it.net > 0.0 }.sumOf { it.net }
            val sideNegative = sideTrades.filter { it.net < 0.0 }.sumOf { -it.net }
            val side03 = sideTrades.count { it.hit03 }
            val sideTotal = sideTrades.size.coerceAtLeast(1)
            val sideProfitFactor = if (sideNegative > 0.0) fmt(sidePositive / sideNegative) else "null"
            return """{"trades":${sideTrades.size},"target_hits":${sideTrades.count { it.reason == "TARGET" }},"stop_first":${sideTrades.count { it.reason == "STOP" }},"time_exits_15m":${sideTrades.count { it.reason == "TIMEOUT_15M" }},"profit_lock_exits":${sideTrades.count { it.reason == "PROFIT_LOCK" }},"gross_0_30_touch":$side03,"net_win_rate_pct":${pct(sideWins.toDouble() / sideTotal)},"net_pnl_inr":${fmt(sideTrades.sumOf { it.net })},"profit_factor":$sideProfitFactor}"""
        }
        val longSummary = sideSummary(done.filter { it.side == "LONG" })
        val shortSummary = sideSummary(done.filter { it.side == "SHORT" })
        val featureAnalysis = entryFeatureAnalysis(done)
        val unresolved03 = unresolved.count { it.hit03 }
        val report = File(reportRoot(), "app/build/reports/historical-backtest")
        report.mkdirs()
        writeTrades(File(report, "trades.csv"), done)

        val closedCount = done.size
        val unresolvedCount = unresolved.size
        val periodStart = java.time.Instant.ofEpochMilli(axis.first().t).toString()
        val periodEnd = java.time.Instant.ofEpochMilli(axis.last().t + STEP - 1L).toString()
        val symbolsJson = symbols.joinToString(",") { "\"$it\"" }
        val oneMinuteRejectReasonsJson = oneMinuteRejectReasons.entries.joinToString(",") { entry ->
            "\"" + entry.key + "\":" + entry.value
        }
        val summary = """
        {
          "strategy_version":"2.9.16",
          "source_commit":"${System.getenv("GITHUB_SHA") ?: "not-set"}",
          "target_entries":$WANTED,
          "maximum_holding_time_minutes":15,
          "btc_regime_overlay":"BtcMarketRegimePolicy reconstructed from the latest 80 completed BTC 3m bars; score adjustment applied before the one-minute shortlist, matching live scanner order.",
          "money_risk_limits_enabled":false,
          "stop_loss_source":"ShortTermMovementIntelligence latest completed 3m signal-candle low/high with a 0.05 x recent 15-bar ATR buffer; technical stop retained without fixed INR risk ceiling",
          "reporting_notional_inr_per_trade":$NOTIONAL,
          "reporting_notional_note":"Fixed notional converts percentage return into comparable INR P&L; it does not cap stop-loss distance or monetary risk.",
          "simultaneous_position_slots":$MAX_OPEN,
          "slot_limit_note":"Five concurrent slots mirror production PaperEngine capacity; this is not a per-trade or aggregate monetary risk limit.",
          "time_exit_count":$timeExits,
          "entries_opened":$entries,
          "closed_trades":$closedCount,
          "unresolved_open_positions_at_data_end":$unresolvedCount,
          "unresolved_with_0_30_gross_touch":$unresolved03,
          "target_hits":$targetHits,
          "stop_first_misses":$stopFirst,
          "time_exits_15m":$timeExits,
          "minimum_profit_lock_exits":$profitLockExits,
          "target_hit_rate_among_closed_pct":$targetRate,
          "gross_0_30_touch_among_closed":$gross03Hits,
          "gross_0_30_touch_rate_among_closed_pct":$gross03Rate,
          "target_misses_stop_first_with_0_30_touch":$gross03OnMisses,
          "among_target_misses_stop_first_0_30_rate_pct":$missRate,
          "target_misses_stop_first_without_0_30_touch":$no03AfterStop,
          "net_win_rate_pct":$winRate,
          "average_net_return_pct_per_closed_trade":$avgNet,
          "total_net_pnl_inr":$totalNet,
          "profit_factor":$pf,
          "average_planned_target_gross_pct":$avgTarget,
          "median_holding_minutes":$medianHold,
          "maximum_holding_minutes":$maximumHold,
          "average_winning_trade_inr":$averageWinInr,
          "average_losing_trade_abs_inr":$averageLossInr,
          "long":$longSummary,
          "short":$shortSummary,
          "entry_feature_analysis":$featureAnalysis,
          "scan_timestamps":$scans,
          "raw_signal_candidates":$rawCandidates,
          "final_quote_verified_candidates":$verifiedCandidates,
          "rejected_entry_drift_or_direction":$rejectDrift,
          "rejected_1m_execution_confirmation":$rejectOneMinute,
          "rejected_1m_direction_confirmation":$rejectOneMinuteConfirmation,
          "rejected_target_eta":$rejectTargetEta,
          "one_minute_rejection_reasons":{$oneMinuteRejectReasonsJson},
          "rejected_beyond_bounded_1m_shortlist":$rejectBeyondShortlist,
          "average_max_adverse_excursion_pct":$averageMae,
          "median_max_adverse_excursion_pct":$medianMae,
          "rejected_net_cost_floor":$rejectCost,
          "rejected_structural":$rejectStructure,
          "rejected_score_or_duplicate":$rejectScore,
          "full_five_slot_skips":$slotFull,
          "period_start_utc":"$periodStart",
          "period_end_utc":"$periodEnd",
          "one_minute_confirmation":"Six latest completed 1m bars aligned to the final closed 3m bar; same-trade lookahead is excluded",
          "maximum_estimated_target_eta_minutes":12.0,
          "target_eta_method":"Five-interval signed 1m movement is discounted to 70% before estimating time to planned gross target",
          "fees":"0.0375% per side; 0.075% round trip",
          "funding":"historical Binance funding rates included",
          "gross_0_30_definition":"mark price reaches +0.30% in trade direction relative to actual entry fill before fees and exit slippage",
          "unresolved_policy":"positions close at structural stop, profitable target, or 15-minute mark-price close; data-end open positions remain unresolved and are excluded from closed hit-rate denominators",
          "same_bar_ambiguity":"if stop and target are both touched in a 3m mark bar, stop is assumed first",
          "limitations":[
            "Current top-of-book spread is held constant per symbol because historical order-book snapshots are unavailable.",
            "Only the 60 symbols in the archived dataset are replayed, not the live scanner's 600-symbol analysis universe; symbols were selected using the final 24h movement/range/turnover and have survivorship/look-ahead bias.",
            "15m/1h trend, BTC 3m regime, BTC-relative strength, structure and taker-volume context are reconstructed from completed 3m OHLCV; historical OI and order-book snapshots are unavailable and were left neutral.",
            "3m OHLC cannot reveal intrabar tick order; ambiguous bars are resolved stop-first.",
            "1m trade candles are included for independent execution-direction confirmation.",
            "15-minute maximum holding-time exit closes at historical mark close when neither stop nor target has triggered."
          ],
          "symbols":[$symbolsJson],
          "dataset_metadata":$meta
        }
        """.trimIndent()
        File(report, "summary.json").writeText(summary, Charsets.UTF_8)
        println("2.9.16 replay entries=$entries closed=$closedCount target=$targetHits stop=$stopFirst time=$timeExits profitLock=$profitLockExits gross03=$gross03Hits 1mVeto=$rejectOneMinute unresolved=$unresolvedCount")
        assertEquals("A replay labelled 1,000-trade must actually open exactly 1,000 trades", WANTED, entries)
        assertEquals("All 1,000 trades must close inside the dataset under the 15m exit", WANTED, closedCount)
        assertEquals("No position may remain unresolved after the replay window", 0, unresolvedCount)
    }

    private fun entryFeatures(
        plan: ShortTermMovementPlan,
        minute: ShortHorizonConfirmation,
        targetEtaMinutes: Double,
        btcRegimeAdjustment: Double,
        btcRegimeAlignment: Double,
        contextScoreAdjustment: Double,
        contextFeatures: Map<String, Double>
    ): Map<String, Double> = linkedMapOf(
        "score" to plan.score,
        "btc_regime_adjustment" to btcRegimeAdjustment,
        "btc_regime_alignment" to btcRegimeAlignment,
        "advanced_ranked_score" to (
            plan.score + btcRegimeAdjustment + contextScoreAdjustment
        ).coerceIn(0.0, 98.0),
        "directional_votes" to plan.directionalVotes.toDouble(),
        "atr3m_pct" to plan.atrPct,
        "rsi7" to plan.rsi7,
        "directional_rsi_slope" to plan.directionalRsiSlope,
        "directional_momentum3m_pct" to plan.directionalMomentumPct,
        "directional_ema_separation_pct" to plan.directionalEmaSeparationPct,
        "relative_volume" to plan.relativeVolume,
        "candle_body_fraction" to plan.candleBodyFraction,
        "directional_close_location" to plan.directionalCloseLocation,
        "directional_vwap_distance_pct" to plan.directionalVwapDistancePct,
        "adx" to plan.adx,
        "directional_di_gap" to plan.directionalDiGap,
        "directional_taker_ratio" to plan.directionalTakerRatio,
        "atr_expansion" to plan.atrExpansion,
        "ema_stretch3m_pct" to plan.emaStretchPct,
        "directional_breakout" to if (plan.directionalBreakout) 1.0 else 0.0,
        "structural_room_pct" to plan.structuralRoomPct,
        "stop_pct" to plan.stopPct,
        "target_gross_pct" to plan.targetGrossPct,
        "expected_move_pct" to plan.expectedGrossMovePct,
        "capacity_to_target_ratio" to (plan.expectedGrossMovePct / plan.targetGrossPct),
        "net_reward_risk" to plan.netRewardRisk,
        "spread_pct" to plan.spreadPct,
        "minute_momentum_pct" to minute.signedMomentumPct,
        "minute_ema_stretch_pct" to minute.emaStretchPct,
        "minute_aligned_bars" to minute.alignedBars.toDouble(),
        "minute_atr_pct" to minute.atrPct,
        "minute_directional_close_location" to minute.directionalCloseLocation,
        "minute_directional_ema_slope_pct" to minute.directionalEmaSlopePct,
        "estimated_target_eta_minutes" to targetEtaMinutes
    ).apply {
        put("context_score_adjustment", contextScoreAdjustment)
        put("advanced_ranked_score", (
            plan.score + btcRegimeAdjustment + contextScoreAdjustment
        ).coerceIn(0.0, 98.0))
        putAll(contextFeatures)
    }

    private fun update(p: Position, b: Bar): Closed? {
        val long = p.side == "LONG"
        val adverse = if (long) (p.entry - b.ml) / p.entry * 100.0
            else (b.mh - p.entry) / p.entry * 100.0
        if (adverse.isFinite()) p.maxAdverse = maxOf(p.maxAdverse, adverse.coerceAtLeast(0.0))
        fun netAt(exit: Double): Double {
            val fill = if (long) exit * (1.0 - p.slip) else exit * (1.0 + p.slip)
            val q = NOTIONAL / p.entry
            val gross = if (long) (fill - p.entry) * q else (p.entry - fill) * q
            return gross - NOTIONAL * NetProfitPolicy.FEE_PER_SIDE_RATE -
                fill * q * NetProfitPolicy.FEE_PER_SIDE_RATE + p.fundingPnl
        }
        val openStop = if (long) b.mo <= p.stop else b.mo >= p.stop
        val openTarget = if (long) b.mo >= p.target else b.mo <= p.target
        val stopExit = if (long) if (b.mo <= p.stop) b.mo else p.stop
            else if (b.mo >= p.stop) b.mo else p.stop
        val targetExit = if (long) if (b.mo >= p.target) b.mo else p.target
            else if (b.mo <= p.target) b.mo else p.target
        if (openStop) return close(p, b, stopExit, "STOP")
        if (openTarget) {
            p.hit03 = true
            p.maxFav = maxOf(p.maxFav, MIN_03)
            return close(p, b, targetExit, "TARGET")
        }
        val stopHit = if (long) b.ml <= p.stop else b.mh >= p.stop
        val targetHit = if (long) b.mh >= p.target else b.ml <= p.target
        if (stopHit && targetHit) return close(p, b, stopExit, "STOP")
        if (stopHit) return close(p, b, stopExit, "STOP")
        if (targetHit) {
            p.hit03 = true
            p.maxFav = maxOf(p.maxFav, MIN_03)
            return close(p, b, targetExit, "TARGET")
        }

        // Conservative OHLC lock: arm only after a prior completed candle reached
        // the fee/slippage-adjusted minimum net-profit floor. If arm and retracement
        // occur in the same 3m bar, intrabar order is unknown, so do not assume it.
        val floor = NetProfitPolicy.marketPriceForNetTarget(
            p.side, p.entry, NetProfitPolicy.MIN_ACTIONABLE_NET_TARGET_PCT,
            NetProfitPolicy.FEE_PER_SIDE_RATE, p.slip
        )
        val floorGrossPct = NetProfitPolicy.grossMovePctForNetTarget(
            p.side, p.entry, NetProfitPolicy.MIN_ACTIONABLE_NET_TARGET_PCT,
            NetProfitPolicy.FEE_PER_SIDE_RATE, p.slip
        )
        if (floor != null && floorGrossPct != null && p.maxFav + 1e-9 >= floorGrossPct) {
            val floorTouched = if (long) b.ml <= floor else b.mh >= floor
            if (floorTouched) {
                val lockExit = if (long) {
                    if (b.mo <= floor) b.mo else floor
                } else {
                    if (b.mo >= floor) b.mo else floor
                }
                if (netAt(lockExit) > 0.0) return close(p, b, lockExit, "PROFIT_LOCK")
            }
        }

        val fav = if (long) (b.mh / p.entry - 1.0) * 100.0 else (1.0 - b.ml / p.entry) * 100.0
        if (fav.isFinite()) p.maxFav = maxOf(p.maxFav, fav)
        if (fav + 1e-9 >= MIN_03) p.hit03 = true
        if (b.t + STEP - p.opened >= MAX_HOLD_MS) {
            return close(p, b, b.mc, "TIMEOUT_15M")
        }
        return null
    }

    private fun close(p: Position, b: Bar, exit: Double, reason: String): Closed {
        val long = p.side == "LONG"
        val fill = if (long) exit * (1.0 - p.slip) else exit * (1.0 + p.slip)
        val q = NOTIONAL / p.entry
        val gross = if (long) (fill - p.entry) * q else (p.entry - fill) * q
        val net = gross - NOTIONAL * NetProfitPolicy.FEE_PER_SIDE_RATE -
            fill * q * NetProfitPolicy.FEE_PER_SIDE_RATE + p.fundingPnl
        val grossPct = if (long) (exit / p.entry - 1.0) * 100.0 else (1.0 - exit / p.entry) * 100.0
        return Closed(p.sym, p.side, p.opened, b.t + STEP - 1L, p.entry, exit,
            p.grossTarget, grossPct, net, p.hit03, p.maxFav, p.fundingPnl, p.fundingCount,
            p.maxAdverse, reason, p.features)
    }

    private fun settle(p: Position, b: Bar) {
        while (p.fundIndex < p.funds.size) {
            val f = p.funds[p.fundIndex]
            if (f.t > b.t) break
            p.fundIndex++
            if (f.t < p.opened) continue
            val mark = f.mark.takeIf { it > 0.0 } ?: b.mo
            val notional = NOTIONAL * mark / p.entry
            p.fundingPnl += (if (p.side == "LONG") -1.0 else 1.0) * notional * f.rate
            p.fundingCount++
        }
    }

    private fun lowerBound(list: List<Fund>, time: Long): Int {
        var lo = 0
        var hi = list.size
        while (lo < hi) {
            val mid = (lo + hi) ushr 1
            if (list[mid].t < time) lo = mid + 1 else hi = mid
        }
        return lo
    }

    private fun readMarket(
        funds: Map<String, List<Fund>>,
        minutes: Map<String, List<MinuteBar>>
    ): Map<String, Series> {
        val input = javaClass.getResourceAsStream("/spled_2_9_16_market.csv.gz")
            ?: error("Missing market data; downloader did not run.")
        val grouped = linkedMapOf<String, MutableList<Bar>>()
        GZIPInputStream(input).bufferedReader().use { r ->
            r.readLine()
            while (true) {
                val f = r.readLine()?.split(',') ?: break
                if (f.size < 13) continue
                grouped.getOrPut(f[0]) { mutableListOf() } += Bar(
                    f[1].toLong(),
                    OhlcCandle(f[2].toDouble(), f[3].toDouble(), f[4].toDouble(),
                        f[5].toDouble(), f[6].toDouble(), f[7].toDouble()),
                    f[8].toDouble(), f[9].toDouble(), f[10].toDouble(), f[11].toDouble(), f[12].toDouble()
                )
            }
        }
        return grouped.mapValues { (sym, bars) ->
            Series(
                bars = bars,
                candles = bars.map { it.c },
                funds = funds[sym].orEmpty(),
                minutes = minutes[sym].orEmpty(),
                fifteenMinuteBars = aggregateBars(bars, 5),
                oneHourBars = aggregateBars(bars, 20)
            )
        }
    }

    private fun aggregateBars(bars: List<Bar>, factor: Int): List<HigherBar> {
        val result = mutableListOf<HigherBar>()
        val duration = STEP * factor
        var index = 0
        while (index + factor <= bars.size) {
            val start = bars[index].t
            if (start % duration != 0L) {
                index++
                continue
            }
            val group = bars.subList(index, index + factor)
            if (group.indices.any { group[it].t != start + it * STEP }) {
                index++
                continue
            }
            val first = group.first().c
            val last = group.last().c
            val takerValues = group.mapNotNull { it.c.takerBuyVolume }
            result += HigherBar(
                start,
                OhlcCandle(
                    open = first.open,
                    high = group.maxOf { it.c.high },
                    low = group.minOf { it.c.low },
                    close = last.close,
                    volume = group.sumOf { it.c.volume },
                    takerBuyVolume = if (takerValues.size == factor) takerValues.sum() else null
                )
            )
            index += factor
        }
        return result
    }

    /** Uses only higher-timeframe candles fully closed by the current 3m close. */
    private fun completedHigherBars(
        bars: List<HigherBar>,
        throughTimeMs: Long,
        intervalMs: Long
    ): List<OhlcCandle> {
        var low = 0
        var high = bars.size
        val lastAllowedOpen = throughTimeMs - intervalMs
        while (low < high) {
            val mid = (low + high) ushr 1
            if (bars[mid].t <= lastAllowedOpen) low = mid + 1 else high = mid
        }
        val endExclusive = low
        return bars.subList((endExclusive - 80).coerceAtLeast(0), endExclusive).map { it.candle }
    }

    private fun rankCandidates(candidates: List<Candidate>): List<Candidate> =
        candidates.sortedWith(
            compareBy<Candidate> {
                FastTargetPriorityPolicy.targetEffortRatio(
                    it.plan.targetGrossPct, it.plan.expectedGrossMovePct
                ) ?: Double.POSITIVE_INFINITY
            }.thenByDescending {
                (it.plan.score + it.btcRegimeAdjustment + it.contextScoreAdjustment)
                    .coerceIn(0.0, 98.0)
            }.thenByDescending { it.plan.score }
        )

    private fun readMinutes(): Map<String, List<MinuteBar>> {
        val input = javaClass.getResourceAsStream("/spled_2_9_16_one_minute.csv.gz")
            ?: error("Missing 1m execution-confirmation data; downloader did not run.")
        val grouped = linkedMapOf<String, MutableList<MinuteBar>>()
        GZIPInputStream(input).bufferedReader().use { reader ->
            reader.readLine()
            while (true) {
                val fields = reader.readLine()?.split(',') ?: break
                if (fields.size < 8) continue
                grouped.getOrPut(fields[0]) { mutableListOf() } += MinuteBar(
                    fields[1].toLong(),
                    fields[2].toDouble(), fields[3].toDouble(), fields[4].toDouble(),
                    fields[5].toDouble(), fields[6].toDouble()
                )
            }
        }
        return grouped.mapValues { (_, bars) -> bars.sortedBy { it.t } }
    }

    private fun lastClosedMinuteCandles(minutes: List<MinuteBar>, latestOpenTime: Long): List<OhlcCandle> {
        var low = 0
        var high = minutes.size
        while (low < high) {
            val mid = (low + high) ushr 1
            if (minutes[mid].t <= latestOpenTime) low = mid + 1 else high = mid
        }
        val endExclusive = low
        val start = (endExclusive - 6).coerceAtLeast(0)
        if (endExclusive - start < 6) return emptyList()
        val selected = minutes.subList(start, endExclusive)
        if (selected.zipWithNext().any { (a, b) -> b.t - a.t != 60_000L }) return emptyList()
        return selected.map { OhlcCandle(it.open, it.high, it.low, it.close, it.volume) }
    }

    private fun readFunds(): Map<String, List<Fund>> {
        val input = javaClass.getResourceAsStream("/spled_2_9_16_funding.csv.gz")
            ?: error("Missing funding data; downloader did not run.")
        val grouped = linkedMapOf<String, MutableList<Fund>>()
        GZIPInputStream(input).bufferedReader().use { r ->
            r.readLine()
            while (true) {
                val f = r.readLine()?.split(',') ?: break
                if (f.size < 4) continue
                grouped.getOrPut(f[0]) { mutableListOf() } += Fund(f[1].toLong(), f[2].toDouble(), f[3].toDouble())
            }
        }
        return grouped.mapValues { it.value.sortedBy { x -> x.t } }
    }

    private fun readResource(path: String): String =
        javaClass.getResourceAsStream(path)?.bufferedReader()?.use { it.readText() } ?: error("Missing $path")

    private fun reportRoot(): File {
        var d = File(System.getProperty("user.dir")).absoluteFile
        while (d.parentFile != null && !File(d, "settings.gradle.kts").exists()) d = d.parentFile
        return d
    }

    private data class FeatureRanking(
        val key: String,
        val auc: Double,
        val higherIsBetter: Boolean,
        val threshold: Double,
        val targetMedian: Double,
        val missMedian: Double
    )

    private fun entryFeatureAnalysis(trades: List<Closed>): String {
        val chronological = trades.sortedBy { it.opened }
        if (chronological.size < 100) {
            return """{"status":"insufficient_sample","trades":${chronological.size},"minimum_required":100}"""
        }
        val splitIndex = (chronological.size * 0.70).toInt().coerceIn(1, chronological.lastIndex)
        val splitTime = chronological[splitIndex].opened
        // Drop boundary-crossing trades from calibration so no outcome straddles
        // the chronological train/holdout boundary.
        val training = chronological.filter { it.closed < splitTime }
        val holdout = chronological.filter { it.opened >= splitTime }
        val trainingTargets = training.filter { it.reason == "TARGET" }
        val trainingMisses = training.filter { it.reason != "TARGET" }
        val holdoutTargets = holdout.filter { it.reason == "TARGET" }
        val holdoutMisses = holdout.filter { it.reason != "TARGET" }

        fun quantile(values: List<Double>, q: Double): Double? {
            val sorted = values.filter { it.isFinite() }.sorted()
            if (sorted.isEmpty()) return null
            val index = ((sorted.size - 1) * q).toInt().coerceIn(0, sorted.lastIndex)
            return sorted[index]
        }
        fun auc(targets: List<Double>, misses: List<Double>): Double? {
            val a = targets.filter { it.isFinite() }
            val b = misses.filter { it.isFinite() }
            if (a.isEmpty() || b.isEmpty()) return null
            var wins = 0.0
            for (x in a) for (y in b) {
                wins += when {
                    x > y -> 1.0
                    x == y -> 0.5
                    else -> 0.0
                }
            }
            return wins / (a.size.toDouble() * b.size.toDouble())
        }
        fun medianFor(rows: List<Closed>, key: String): Double? =
            quantile(rows.mapNotNull { it.features[key] }, 0.50)
        fun targetRate(rows: List<Closed>): Double =
            if (rows.isEmpty()) 0.0 else rows.count { it.reason == "TARGET" }.toDouble() / rows.size
        fun netWinRate(rows: List<Closed>): Double =
            if (rows.isEmpty()) 0.0 else rows.count { it.net > 0.0 }.toDouble() / rows.size
        fun profitFactor(rows: List<Closed>): Double? {
            val gains = rows.filter { it.net > 0.0 }.sumOf { it.net }
            val losses = rows.filter { it.net < 0.0 }.sumOf { -it.net }
            return if (losses > 0.0) gains / losses else null
        }
        fun averageNet(rows: List<Closed>): Double =
            if (rows.isEmpty()) 0.0 else rows.sumOf { it.net } / rows.size

        val rankings = FEATURE_KEYS.mapNotNull { key ->
            val targetValues = trainingTargets.mapNotNull { it.features[key] }.filter { it.isFinite() }
            val missValues = trainingMisses.mapNotNull { it.features[key] }.filter { it.isFinite() }
            if (targetValues.size < 20 || missValues.size < 20) return@mapNotNull null
            val rawAuc = auc(targetValues, missValues) ?: return@mapNotNull null
            val higherIsBetter = rawAuc >= 0.5
            val directionalAuc = maxOf(rawAuc, 1.0 - rawAuc)
            val all = targetValues + missValues
            val threshold = quantile(all, if (higherIsBetter) 0.40 else 0.60)
                ?: return@mapNotNull null
            FeatureRanking(
                key, directionalAuc, higherIsBetter, threshold,
                medianFor(trainingTargets, key) ?: Double.NaN,
                medianFor(trainingMisses, key) ?: Double.NaN
            )
        }.sortedByDescending { it.auc }

        val best = rankings.firstOrNull()?.takeIf { it.auc >= 0.58 }
        val baseTargetRate = targetRate(holdout)
        val baseNetWinRate = netWinRate(holdout)
        val basePf = profitFactor(holdout)
        val baseAvgNet = averageNet(holdout)
        val filtered = if (best == null) emptyList() else holdout.filter { trade ->
            val value = trade.features[best.key]
            value != null && value.isFinite() &&
                if (best.higherIsBetter) value >= best.threshold else value <= best.threshold
        }
        val filteredTargetRate = if (best == null) 0.0 else targetRate(filtered)
        val filteredPf = if (best == null) null else profitFactor(filtered)
        val filteredAvgNet = if (best == null) 0.0 else averageNet(filtered)
        val coveragePct = if (holdout.isEmpty()) 0.0 else filtered.size.toDouble() / holdout.size * 100.0
        val liftPp = (filteredTargetRate - baseTargetRate) * 100.0
        val enoughValidation = holdout.size >= 100 && filtered.size >= 30
        val profitableImprovement = enoughValidation && coveragePct >= 30.0 &&
            liftPp >= 5.0 && filteredAvgNet > baseAvgNet &&
            filteredPf != null && (basePf == null || filteredPf > basePf)
        val status = when {
            holdout.size < 100 || trainingTargets.size < 20 || trainingMisses.size < 20 ->
                "insufficient_sample_for_out_of_sample_decision"
            best == null -> "no_feature_with_training_auc_at_least_0_58"
            profitableImprovement -> "out_of_sample_lift_and_net_expectancy_improved_candidate_rule"
            else -> "candidate_rule_failed_out_of_sample_acceptance_criteria"
        }
        val rankingsJson = rankings.take(10).joinToString(",") { item ->
            """{"feature":"${item.key}","training_auc":${fmt(item.auc)},"keep":"${if (item.higherIsBetter) "above_or_equal" else "below_or_equal"}","threshold":${fmt(item.threshold)},"train_target_median":${fmt(item.targetMedian)},"train_miss_median":${fmt(item.missMedian)}}"""
        }
        val ruleJson = if (best == null) "null" else
            """{"feature":"${best.key}","keep":"${if (best.higherIsBetter) "above_or_equal" else "below_or_equal"}","threshold":${fmt(best.threshold)},"training_auc":${fmt(best.auc)}}"""
        // Search two-feature AND rules using training data only. The holdout is
        // used once, after the single best training rule has been selected.
        data class RuleCut(val key: String, val higherIsBetter: Boolean, val threshold: Double)
        data class PairCandidate(
            val first: RuleCut, val second: RuleCut, val rows: List<Closed>,
            val hitRate: Double, val averageNetInr: Double, val profitFactor: Double?,
            val coverage: Double
        )
        fun passesRule(trade: Closed, rule: RuleCut): Boolean {
            val value = trade.features[rule.key] ?: return false
            if (!value.isFinite()) return false
            return if (rule.higherIsBetter) value >= rule.threshold else value <= rule.threshold
        }
        fun cutsFor(ranking: FeatureRanking): List<RuleCut> {
            val values = training.mapNotNull { it.features[ranking.key] }.filter { it.isFinite() }
            if (values.size < 40) return emptyList()
            val qs = if (ranking.higherIsBetter) listOf(0.35, 0.50) else listOf(0.65, 0.50)
            return qs.mapNotNull { q ->
                quantile(values, q)?.let { RuleCut(ranking.key, ranking.higherIsBetter, it) }
            }
        }

        val pairTrainingBaseHit = targetRate(training)
        val pairTrainingBaseNet = averageNet(training)
        val pairTrainingBasePf = profitFactor(training)
        val pairCandidates = mutableListOf<PairCandidate>()
        val pairFeaturePool = rankings.take(8)
        for (i in pairFeaturePool.indices) {
            for (j in i + 1 until pairFeaturePool.size) {
                for (firstCut in cutsFor(pairFeaturePool[i])) {
                    for (secondCut in cutsFor(pairFeaturePool[j])) {
                        val selected = training.filter { passesRule(it, firstCut) && passesRule(it, secondCut) }
                        val coverage = if (training.isEmpty()) 0.0 else selected.size.toDouble() / training.size
                        if (selected.size < 30 || coverage < 0.30 || coverage > 0.90) continue
                        val hitRate = targetRate(selected)
                        val avgNet = averageNet(selected)
                        val pf = profitFactor(selected)
                        val trainLift = hitRate - pairTrainingBaseHit
                        val improvedPf = pf != null && (pairTrainingBasePf == null || pf > pairTrainingBasePf)
                        if (trainLift >= 0.05 && avgNet > pairTrainingBaseNet && improvedPf) {
                            pairCandidates += PairCandidate(
                                firstCut, secondCut, selected, hitRate, avgNet, pf, coverage
                            )
                        }
                    }
                }
            }
        }
        // Choose only on calibration metrics; do not rank or tune rules on holdout.
        val bestPair = pairCandidates.sortedWith(
            compareByDescending<PairCandidate> { it.averageNetInr - pairTrainingBaseNet }
                .thenByDescending { it.profitFactor ?: 0.0 }
                .thenByDescending { it.hitRate }
        ).firstOrNull()
        val pairHoldoutRows = if (bestPair == null) emptyList() else holdout.filter {
            passesRule(it, bestPair.first) && passesRule(it, bestPair.second)
        }
        val pairHoldoutCoverage = if (holdout.isEmpty()) 0.0
            else pairHoldoutRows.size.toDouble() / holdout.size * 100.0
        val pairHoldoutHitRate = targetRate(pairHoldoutRows)
        val pairHoldoutLiftPp = (pairHoldoutHitRate - baseTargetRate) * 100.0
        val pairHoldoutAvgNet = if (bestPair == null) 0.0 else averageNet(pairHoldoutRows)
        val pairHoldoutPf = if (bestPair == null) null else profitFactor(pairHoldoutRows)
        val pairAccepted = bestPair != null && holdout.size >= 100 &&
            pairHoldoutRows.size >= 30 && pairHoldoutCoverage >= 30.0 &&
            pairHoldoutLiftPp >= 5.0 && pairHoldoutAvgNet > baseAvgNet &&
            pairHoldoutAvgNet > 0.0 && pairHoldoutPf != null &&
            pairHoldoutPf >= 1.0 && (basePf == null || pairHoldoutPf > basePf)
        val pairStatus = when {
            holdout.size < 100 -> "insufficient_holdout_sample"
            bestPair == null -> "no_pair_rule_passed_training_guardrails"
            pairAccepted -> "untouched_holdout_hit_lift_and_positive_expectancy_passed"
            else -> "training_candidate_failed_holdout_acceptance"
        }
        val pairRuleJson = bestPair?.let { candidate ->
            val firstKeep = if (candidate.first.higherIsBetter) "above_or_equal" else "below_or_equal"
            val secondKeep = if (candidate.second.higherIsBetter) "above_or_equal" else "below_or_equal"
            """{"first":{"feature":"${candidate.first.key}","keep":"$firstKeep","threshold":${fmt(candidate.first.threshold)}},"second":{"feature":"${candidate.second.key}","keep":"$secondKeep","threshold":${fmt(candidate.second.threshold)}}}"""
        } ?: "null"
        val pairTrainFilteredPf = bestPair?.profitFactor?.let(::fmt) ?: "null"
        val pairHoldoutFilteredPf = pairHoldoutPf?.let(::fmt) ?: "null"
        val pairBaselineHoldoutPfJson = basePf?.let(::fmt) ?: "null"
        val pairAuditJson = """
        {
          "status":"$pairStatus",
          "search_scope":"AND combinations of two features from the top 8 training-only univariate features; thresholds are training quantiles only.",
          "training_candidate_rules_passing_guardrails":${pairCandidates.size},
          "training_baseline_target_hit_pct":${fmt(pairTrainingBaseHit * 100.0)},
          "training_candidate_target_hit_pct":${bestPair?.let { fmt(it.hitRate * 100.0) } ?: "null"},
          "training_candidate_coverage_pct":${bestPair?.let { fmt(it.coverage * 100.0) } ?: "null"},
          "training_baseline_average_net_inr_per_trade":${fmt(pairTrainingBaseNet)},
          "training_candidate_average_net_inr_per_trade":${bestPair?.let { fmt(it.averageNetInr) } ?: "null"},
          "training_baseline_profit_factor":${pairTrainingBasePf?.let(::fmt) ?: "null"},
          "training_candidate_profit_factor":$pairTrainFilteredPf,
          "candidate_rule":$pairRuleJson,
          "holdout_baseline_target_hit_pct":${fmt(baseTargetRate * 100.0)},
          "holdout_candidate_target_hit_pct":${if (bestPair == null) "null" else fmt(pairHoldoutHitRate * 100.0)},
          "holdout_target_hit_lift_percentage_points":${if (bestPair == null) "null" else fmt(pairHoldoutLiftPp)},
          "holdout_candidate_coverage_pct":${if (bestPair == null) "null" else fmt(pairHoldoutCoverage)},
          "holdout_baseline_average_net_inr_per_trade":${fmt(baseAvgNet)},
          "holdout_candidate_average_net_inr_per_trade":${if (bestPair == null) "null" else fmt(pairHoldoutAvgNet)},
          "holdout_baseline_profit_factor":$pairBaselineHoldoutPfJson,
          "holdout_candidate_profit_factor":$pairHoldoutFilteredPf,
          "accepted_for_production_filter":$pairAccepted,
          "production_filter_enabled":false,
          "acceptance_gate":"At least 100 holdout trades, 30 retained, 30% coverage, +5pp hit-rate lift, positive average net P&L, PF >= 1.0 and improved versus baseline."
        }
        """.trimIndent()

        val holdoutPfJson = basePf?.let(::fmt) ?: "null"
        val filteredPfJson = filteredPf?.let(::fmt) ?: "null"
        val outcomesJson = listOf("TARGET", "STOP", "TIMEOUT_15M", "PROFIT_LOCK").joinToString(",") { reason ->
            """{"reason":"$reason","count":${trades.count { it.reason == reason }}}"""
        }
        return """
        {
          "status":"$status",
          "label_definition":"TARGET means the planned price target was hit before stop or 15-minute exit; every other exit is a target miss.",
          "feature_scope":"Only entry-time 3m plan and completed 1m confirmation values; no post-entry excursion or outcome values are used as predictors.",
          "chronological_split":"70% calibration / 30% untouched holdout by entry time; boundary-crossing trades are excluded from calibration.",
          "training_trades":${training.size},
          "training_target_hits":${trainingTargets.size},
          "training_target_misses":${trainingMisses.size},
          "holdout_trades":${holdout.size},
          "holdout_target_hits":${holdoutTargets.size},
          "holdout_target_misses":${holdoutMisses.size},
          "candidate_rule":$ruleJson,
          "holdout_baseline_target_hit_pct":${fmt(baseTargetRate * 100.0)},
          "holdout_filtered_target_hit_pct":${if (best == null) "null" else fmt(filteredTargetRate * 100.0)},
          "holdout_target_hit_lift_percentage_points":${if (best == null) "null" else fmt(liftPp)},
          "holdout_filter_coverage_pct":${if (best == null || holdout.isEmpty()) "null" else fmt(coveragePct)},
          "holdout_baseline_net_win_rate_pct":${fmt(baseNetWinRate * 100.0)},
          "holdout_baseline_average_net_inr_per_trade":${fmt(baseAvgNet)},
          "holdout_filtered_average_net_inr_per_trade":${if (best == null) "null" else fmt(filteredAvgNet)},
          "holdout_baseline_profit_factor":$holdoutPfJson,
          "holdout_filtered_profit_factor":$filteredPfJson,
          "accepted_for_implementation":${profitableImprovement},
          "implementation_gate":"Require at least 100 holdout trades, at least 30 retained trades, at least 30% coverage, +5 percentage-point target-hit lift, higher average net P&L per trade and higher profit factor.",
          "outcome_counts":[ $outcomesJson ],
          "top_training_features":[ $rankingsJson ],
          "pairwise_rule_audit":$pairAuditJson
        }
        """.trimIndent()
    }

    private fun fmt(x: Double) = String.format(Locale.US, "%.8f", x)
    private fun pct(x: Double) = String.format(Locale.US, "%.4f", x * 100.0)

    private fun writeTrades(file: File, trades: List<Closed>) {
        file.bufferedWriter().use { out ->
            out.appendLine(
                "symbol,side,openedAt,closedAt,entryFill,exitMark,targetGrossPct,realisedGrossPct,netPnlInr,gross03Reached,maxFavourableGrossPct,maxAdverseGrossPct,fundingPnlInr,fundingSettlements,reason," +
                    FEATURE_KEYS.joinToString(",")
            )
            for (t in trades) {
                val base = listOf(
                    t.sym, t.side, t.opened.toString(), t.closed.toString(), fmt(t.entry), fmt(t.exit),
                    fmt(t.targetGross), fmt(t.gross), fmt(t.net), t.hit03.toString(), fmt(t.maxFav),
                    fmt(t.maxAdverse), fmt(t.funding), t.fundCount.toString(), t.reason
                )
                val features = FEATURE_KEYS.map { key ->
                    t.features[key]?.takeIf { it.isFinite() }?.let(::fmt).orEmpty()
                }
                out.appendLine((base + features).joinToString(","))
            }
        }
    }
}
