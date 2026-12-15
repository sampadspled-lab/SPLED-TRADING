package com.spledtrading.app

import android.os.Bundle
import android.content.Context
import android.content.Intent
import android.app.Service
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.isActive
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.ui.platform.LocalContext
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.expandVertically
import androidx.compose.animation.shrinkVertically
import androidx.compose.animation.togetherWith
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.layout.ContentScale
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.util.concurrent.TimeUnit
import java.util.concurrent.ConcurrentHashMap
import java.text.DecimalFormat
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

private val Navy = Color(0xFF0B1020)
private val Panel = Color(0xFF151F34)
private val Panel2 = Color(0xFF1D2B45)
private val Gold = Color(0xFFF0B90B)
private val Green = Color(0xFF39D6A0)
private val Red = Color(0xFFFF7380)
private val Muted = Color(0xFF9AABC8)
private const val START_CAPITAL = 350_000.0
private const val SLOT_CAP = 50_000.0
private const val FX_USDT_INR_ESTIMATE = 1.0
private const val MAX_OPEN_POSITIONS = 5
private const val MAX_SINGLE_TRADE_RISK_FRACTION = 0.005
private const val MAX_AGGREGATE_RISK_FRACTION = 0.02
private const val MAX_HOLD_MS = Long.MAX_VALUE

data class OhlcCandle(val open: Double, val high: Double, val low: Double, val close: Double, val volume: Double)
data class Signal(
    val symbol: String, val side: String, val score: Double, val entry: Double,
    val target: Double, val stop: Double, val stopPct: Double, val reason: String,
    val mlSide: String, val mlConfidence: Double,
    val pullbackEntry: Double = entry, val confirmationPrice: Double = entry,
    val rangeLow: Double = entry, val rangeHigh: Double = entry,
    val rangeHorizonMinutes: Int = 5,
    val executionPrice: Double = entry,
    val sourceCandleCloseTimeMs: Long = 0L,
    val markPrice: Double = entry,
    val indexPrice: Double = entry,
    val fundingRate: Double = 0.0,
    val nextFundingTimeMs: Long = 0L,
    val openInterestChange5mPct: Double? = null,
    val takerBuySellRatio: Double? = null,
    val spreadPct: Double = 0.0,
    val targetNetPct: Double = NetProfitPolicy.MIN_NET_PROFIT_PCT
)
data class PaperPosition(
    val id: String, val slot: Int, val symbol: String, val side: String,
    val entry: Double, val qty: Double, val exposureInr: Double, val collateralInr: Double,
    val riskInr: Double, val stop: Double, val target: Double, val openedAt: Long,
    val entryCost: Double, val feeRate: Double, val slipRate: Double,
    var lastPrice: Double, var peakPrice: Double, var targetReached: Boolean = false
)
data class ClosedTrade(
    val symbol: String, val side: String, val entry: Double, val exit: Double,
    val pnl: Double, val reason: String, val closedAt: Long
)
data class FuturesPremium(
    val markPrice: Double,
    val indexPrice: Double,
    val fundingRate: Double,
    val nextFundingTimeMs: Long,
    val updatedAt: Long
)
data class ScanResult(
    val signals: List<Signal>, val prices: Map<String, Double>,
    val discovered: Int, val analysed: Int, val rejectionReasons: Map<String, Int>,
    val futuresPremiums: Map<String, FuturesPremium> = emptyMap()
)
data class BacktestSummary(
    val symbol: String, val trades: Int, val wins: Int, val losses: Int,
    val netPct: Double, val maxDrawdownPct: Double, val profitFactor: Double
)

data class MlPrediction(val side: String, val confidence: Double, val probabilities: Map<String, Double>)

private object MlModel {
    @Volatile private var model: JSONObject? = null
    @Volatile var status: String = "USDⓈ-M Futures model not loaded"
    @Volatile var validationSummary: String = "No validated USDⓈ-M Futures model · technical engine only"

    fun load(json: String) {
        try {
            val parsed = JSONObject(json)
            require(parsed.optString("model_type") == "standardized_multinomial_logistic_regression")
            require(parsed.optString("market_type") == "BINANCE_USD_M_FUTURES_USDT_PERPETUAL") { "Spot or non-USD-M model rejected" }
            require(parsed.getJSONArray("features").length() == 8)
            val accuracy = parsed.optDouble("validation_accuracy", Double.NaN)
            val balanced = parsed.optDouble("validation_balanced_accuracy", Double.NaN)
            require(accuracy.isFinite() && balanced.isFinite()) { "Missing chronological holdout metrics" }
            validationSummary = "USDⓈ-M Futures chronological holdout · accuracy ${"%.2f".format(accuracy * 100)}% · balanced ${"%.2f".format(balanced * 100)}%"
            if (balanced < 0.40) {
                model = null
                status = "Futures ML disabled · holdout balanced accuracy below 40%"
                return
            }
            model = parsed
            status = "USDⓈ-M Futures ML ${parsed.optString("version")} loaded · advisory only"
        } catch (e: Exception) {
            model = null
            status = "Futures ML unavailable · ${e.message?.take(60) ?: "invalid model"}"
            validationSummary = "No validated USDⓈ-M Futures model · technical engine only"
        }
    }

    fun predict(features: DoubleArray): MlPrediction? {
        val m = model ?: return null
        if (features.size != 8 || features.any { !it.isFinite() }) return null
        val means=m.getJSONArray("mean"); val scales=m.getJSONArray("scale"); val medians=m.getJSONArray("impute_median")
        val classes=m.getJSONArray("classes"); val coef=m.getJSONArray("coef"); val intercept=m.getJSONArray("intercept")
        val logits=DoubleArray(classes.length())
        for (c in 0 until classes.length()) {
            var z=intercept.getDouble(c)
            for (j in features.indices) {
                val raw=if(features[j].isFinite()) features[j] else medians.getDouble(j)
                val scaled=(raw-means.getDouble(j))/scales.getDouble(j).coerceAtLeast(1e-12)
                z += coef.getJSONArray(c).getDouble(j)*scaled
            }
            logits[c]=z
        }
        val maxLogit=logits.maxOrNull() ?: return null
        val exps=logits.map { kotlin.math.exp((it-maxLogit).coerceIn(-60.0,60.0)) }
        val total=exps.sum().coerceAtLeast(1e-12)
        val probs=(0 until classes.length()).associate { i -> classes.getString(i) to (exps[i]/total) }
        val best=probs.maxByOrNull { it.value } ?: return null
        if(best.value < m.optDouble("minimum_class_confidence",0.40)) return MlPrediction("NO_TRADE",best.value,probs)
        return MlPrediction(best.key,best.value,probs)
    }
}

private object BinancePublic {
    private class BinanceRateLimitException(code: Int, body: String) :
        IllegalStateException("Binance rate limited the scanner (HTTP $code). Back off before retrying. $body")

    private val HOSTS = listOf("https://fapi.binance.com")
    private fun get(path: String): String {
        var lastError: Exception? = null
        for (host in HOSTS) {
            val c = try { URL(host + path).openConnection() as HttpURLConnection }
                catch (e: Exception) { lastError = e; continue }
            try {
                c.requestMethod = "GET"
                c.connectTimeout = 5_000
                c.readTimeout = 8_000
                c.setRequestProperty("User-Agent", "SPLED-TRADING-Paper/2.0")
                val code = c.responseCode
                val stream = if (code in 200..299) c.inputStream else c.errorStream
                val body = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
                if (code == 418 || code == 429) {
                    throw BinanceRateLimitException(code, body.take(120))
                }
                if (code !in 200..299) throw IllegalStateException("Binance HTTP $code: ${body.take(120)}")
                return body
            } catch (e: BinanceRateLimitException) {
                throw e
            } catch (e: Exception) { lastError = e }
            finally { c.disconnect() }
        }
        throw IllegalStateException("Binance connection failed on all public endpoints: ${lastError?.message ?: "network unavailable"}")
    }

    suspend fun fetchPrices(symbols: List<String>): Map<String, Double> = withContext(Dispatchers.IO) {
        if (symbols.isEmpty()) return@withContext emptyMap()
        val wanted = symbols.toSet()
        val rows = JSONArray(get("/fapi/v2/ticker/price"))
        buildMap {
            for (i in 0 until rows.length()) {
                val row = rows.getJSONObject(i)
                val symbol = row.optString("symbol")
                val value = row.optString("price").toDoubleOrNull() ?: Double.NaN
                if (symbol in wanted && value.isFinite() && value > 0.0) put(symbol, value)
            }
        }
    }

    private val wsClient = OkHttpClient.Builder()
        .pingInterval(20, TimeUnit.SECONDS)
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .build()

    fun connectTickerStream(
        symbols: List<String>,
        onPrice: (String, Double) -> Unit,
        onMarkData: (String, FuturesPremium) -> Unit,
        onState: (String) -> Unit
    ): WebSocket? {
        val eligible = symbols.distinct().take(250)
        val tickerStreams = eligible.map { it.lowercase(Locale.US) + "@ticker" }
        // Contract last price is tracked for the full scanner universe; mark streams are prioritised
        // for the five open positions and one user-selected chart symbol.
        val markStreams = eligible.take(MAX_OPEN_POSITIONS + 1).map { it.lowercase(Locale.US) + "@markPrice@1s" }
        val streams = (tickerStreams + markStreams).joinToString("/")
        if (streams.isBlank()) return null
        val request = Request.Builder().url("wss://fstream.binance.com/market/stream?streams=$streams").build()
        return wsClient.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                onState("USDⓈ-M WebSocket connected · ${eligible.size} ticker + mark feeds")
            }
            override fun onMessage(webSocket: WebSocket, text: String) {
                try {
                    val root = JSONObject(text)
                    val data = root.optJSONObject("data") ?: root
                    val symbol = data.optString("s")
                    if (symbol.isBlank()) return
                    val event = data.optString("e")
                    if (event == "markPriceUpdate" || (data.has("p") && data.has("r") && data.has("T"))) {
                        val mark = data.optString("p").toDoubleOrNull() ?: return
                        val index = data.optString("i").toDoubleOrNull() ?: return
                        val funding = data.optString("r").toDoubleOrNull() ?: return
                        val nextFunding = data.optLong("T", 0L)
                        if (mark > 0.0 && index > 0.0 && funding.isFinite() && nextFunding > 0L) {
                            onMarkData(symbol, FuturesPremium(mark, index, funding, nextFunding, data.optLong("E", System.currentTimeMillis())))
                        }
                    } else {
                        val lastPrice = data.optString("c").toDoubleOrNull() ?: return
                        if (lastPrice > 0.0) onPrice(symbol, lastPrice)
                    }
                } catch (_: Exception) { }
            }
            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { onState("WebSocket reconnecting") }
            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) { onState("WebSocket error · connection closed ($code)") }
            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                onState("WebSocket error · ${t.message?.take(70) ?: "connection failed"}")
            }
        })
    }

    suspend fun fetchPremiumIndex(): Map<String, FuturesPremium> = withContext(Dispatchers.IO) {
        val rows = JSONArray(get("/fapi/v1/premiumIndex"))
        buildMap {
            for (i in 0 until rows.length()) {
                val row = rows.getJSONObject(i)
                val symbol = row.optString("symbol")
                val mark = row.optString("markPrice").toDoubleOrNull() ?: continue
                val index = row.optString("indexPrice").toDoubleOrNull() ?: continue
                val funding = row.optString("lastFundingRate").toDoubleOrNull() ?: continue
                val nextFunding = row.optLong("nextFundingTime", 0L)
                if (symbol.isNotBlank() && mark > 0.0 && index > 0.0 && nextFunding > 0L) {
                    put(symbol, FuturesPremium(mark, index, funding, nextFunding, row.optLong("time", System.currentTimeMillis())))
                }
            }
        }
    }

    suspend fun fetchOpenInterestChange5m(symbol: String): Double? = withContext(Dispatchers.IO) {
        val rows = JSONArray(get("/futures/data/openInterestHist?symbol=$symbol&period=5m&limit=2"))
        if (rows.length() < 2) return@withContext null
        val oldRow = rows.getJSONObject(rows.length() - 2)
        val newRow = rows.getJSONObject(rows.length() - 1)
        val previous = oldRow.optString("sumOpenInterestValue").toDoubleOrNull()
            ?: oldRow.optString("sumOpenInterest").toDoubleOrNull() ?: return@withContext null
        val latest = newRow.optString("sumOpenInterestValue").toDoubleOrNull()
            ?: newRow.optString("sumOpenInterest").toDoubleOrNull() ?: return@withContext null
        FuturesContractPolicy.openInterestChangePct(previous, latest)
    }

    suspend fun fetchTakerBuySellRatio(symbol: String): Double? = withContext(Dispatchers.IO) {
        val rows = JSONArray(get("/futures/data/takerlongshortRatio?symbol=$symbol&period=5m&limit=1"))
        if (rows.length() == 0) return@withContext null
        rows.getJSONObject(rows.length() - 1).optString("buySellRatio")
            .toDoubleOrNull()?.takeIf { it.isFinite() && it > 0.0 }
    }

    suspend fun fetchCandles(symbol: String, interval: String): List<OhlcCandle> = withContext(Dispatchers.IO) {
        val raw = JSONArray(get("/fapi/v1/klines?symbol=$symbol&interval=$interval&limit=72"))
        (0 until raw.length()).map { i ->
            val k = raw.getJSONArray(i)
            OhlcCandle(k.getString(1).toDouble(), k.getString(2).toDouble(),
                k.getString(3).toDouble(), k.getString(4).toDouble(), k.getString(5).toDouble())
        }
    }

    suspend fun backtest(symbol: String): BacktestSummary = withContext(Dispatchers.IO) {
        val raw = closedCandles(JSONArray(get("/fapi/v1/klines?symbol=$symbol&interval=15m&limit=1000")))
        val candles = (0 until raw.length()).map { i ->
            val k = raw.getJSONArray(i)
            OhlcCandle(k.getString(1).toDouble(), k.getString(2).toDouble(),
                k.getString(3).toDouble(), k.getString(4).toDouble(), k.getString(5).toDouble())
        }
        var side = ""
        var entry = 0.0
        var equity = 1.0
        var peak = 1.0
        var maxDd = 0.0
        var wins = 0
        var losses = 0
        var grossWin = 0.0
        var grossLoss = 0.0
        var trades = 0
        for (i in 60 until candles.size) {
            val closes = candles.take(i).map { it.close }
            val fast = ema(closes.takeLast(60), 9)
            val slow = ema(closes.takeLast(60), 21)
            val r = rsi(closes)
            val signalSide = when {
                fast > slow && r in 52.0..68.0 -> "LONG"
                fast < slow && r in 32.0..48.0 -> "SHORT"
                else -> ""
            }
            val px = candles[i].close
            if (side.isNotEmpty()) {
                val move = if (side == "LONG") (px / entry - 1.0) else (entry / px - 1.0)
                val reverse = signalSide.isNotEmpty() && signalSide != side
                if (move >= 0.007 || reverse) {
                    val net = move - 0.0025
                    equity *= (1.0 + net)
                    trades++
                    if (net > 0) { wins++; grossWin += net } else { losses++; grossLoss += -net }
                    side = ""
                    peak = max(peak, equity)
                    maxDd = max(maxDd, (peak - equity) / peak * 100.0)
                }
            }
            if (side.isEmpty() && signalSide.isNotEmpty()) {
                side = signalSide
                entry = px
            }
        }
        val pf = if (grossLoss > 0) grossWin / grossLoss else if (grossWin > 0) 99.0 else 0.0
        BacktestSummary(symbol, trades, wins, losses, (equity - 1.0) * 100.0, maxDd, pf)
    }

    suspend fun scan(onUniverseReady: (Map<String, Double>) -> Unit = {}): ScanResult = withContext(Dispatchers.IO) {
        val info = JSONObject(get("/fapi/v1/exchangeInfo")).getJSONArray("symbols")
        val tickers = JSONArray(get("/fapi/v1/ticker/24hr"))
        val books = JSONArray(get("/fapi/v1/ticker/bookTicker"))
        val allowed = HashSet<String>()
        for (i in 0 until info.length()) {
            val s = info.getJSONObject(i)
            val symbol = s.optString("symbol")
            if (FuturesContractPolicy.isEligibleUsdtPerpetual(
                    symbol, s.optString("baseAsset"), s.optString("quoteAsset"),
                    s.optString("marginAsset"), s.optString("contractType"), s.optString("status")
                )
            ) allowed.add(symbol)
        }

        val spreads = mutableMapOf<String, Double>()
        for (i in 0 until books.length()) {
            val row = books.optJSONObject(i) ?: continue
            val symbol = row.optString("symbol")
            val bid = row.optString("bidPrice").toDoubleOrNull() ?: continue
            val ask = row.optString("askPrice").toDoubleOrNull() ?: continue
            val mid = (bid + ask) / 2.0
            if (symbol.isNotBlank() && bid > 0.0 && ask >= bid && mid > 0.0) {
                val spread = (ask - bid) / mid * 100.0
                if (spread.isFinite() && spread >= 0.0) spreads[symbol] = spread
            }
        }

        val ranked = (0 until tickers.length()).map { tickers.getJSONObject(it) }
            .filter { it.optString("symbol") in allowed && it.optDouble("quoteVolume") >= 1_000_000.0 }
            .sortedByDescending {
                val move = kotlin.math.abs(it.optDouble("priceChangePercent"))
                val liquidity = kotlin.math.ln1p(it.optDouble("quoteVolume").coerceAtLeast(0.0))
                move * 0.70 + liquidity * 0.30
            }
            .take(500)

        val signals = mutableListOf<Signal>()
        val rejectionReasons = mutableMapOf<String, Int>()
        var analysedCount = 0
        val btcTrend = try {
            val btc5 = closedCandles(JSONArray(get("/fapi/v1/klines?symbol=BTCUSDT&interval=5m&limit=80")))
            val closes = (0 until btc5.length()).map { btc5.getJSONArray(it).getDouble(4) }
            when {
                ema(closes, 9) > ema(closes, 21) * 1.001 -> "BULL"
                ema(closes, 9) < ema(closes, 21) * .999 -> "BEAR"
                else -> "SIDEWAYS"
            }
        } catch (_: Exception) { "UNKNOWN" }
        val prices = mutableMapOf<String, Double>()
        ranked.forEach { row ->
            val px = row.optDouble("lastPrice", Double.NaN)
            if (px.isFinite() && px > 0.0) prices[row.optString("symbol")] = px
        }
        onUniverseReady(prices.toMap())

        for (t in ranked.take(250)) {
            val symbol = t.optString("symbol")
            try {
                val k1 = closedCandles(JSONArray(get("/fapi/v1/klines?symbol=$symbol&interval=1m&limit=100")))
                val k5 = closedCandles(JSONArray(get("/fapi/v1/klines?symbol=$symbol&interval=5m&limit=60")))
                if (k1.length() >= 60 && k5.length() >= 30) analysedCount++
                val spread = spreads[symbol] ?: Double.NaN
                val sig = buildFiveMinuteSignal(symbol, k1, k5, spread)
                if (sig == null) {
                    rejectionReasons["No 5m confluence / spread / net-move / risk gate"] =
                        (rejectionReasons["No 5m confluence / spread / net-move / risk gate"] ?: 0) + 1
                } else {
                    val regimePenalty = if ((btcTrend == "BULL" && sig.side == "SHORT") ||
                        (btcTrend == "BEAR" && sig.side == "LONG")) 5.0 else 0.0
                    signals.add(sig.copy(score = (sig.score - regimePenalty).coerceIn(0.0, 99.0),
                        reason = sig.reason + if (regimePenalty > 0) " · BTC counter-trend (-5)" else " · BTC $btcTrend"))
                }
            } catch (e: BinanceRateLimitException) {
                rejectionReasons["Binance rate limit · scan paused"] =
                    (rejectionReasons["Binance rate limit · scan paused"] ?: 0) + 1
                break
            } catch (_: Exception) {
                rejectionReasons["Market data unavailable"] =
                    (rejectionReasons["Market data unavailable"] ?: 0) + 1
            }
        }

        val candidates = signals.sortedByDescending { it.score }.take(20)
        val livePrices = if (candidates.isEmpty()) emptyMap() else
            runCatching { fetchPrices(candidates.map { it.symbol }) }.getOrDefault(emptyMap())
        val allPremiums = runCatching { fetchPremiumIndex() }.getOrDefault(emptyMap())
        val now = System.currentTimeMillis()
        val verified = mutableListOf<Signal>()
        for (signal in candidates) {
            val livePrice = livePrices[signal.symbol]
            val premium = allPremiums[signal.symbol]
            val basicAccepted = livePrice != null && premium != null &&
                premium.updatedAt > 0L && now - premium.updatedAt in 0L..30_000L &&
                SignalFreshnessPolicy.isFresh(signal.sourceCandleCloseTimeMs, now) &&
                SignalFreshnessPolicy.isEntryDriftAcceptable(signal.entry, livePrice) &&
                SignalFreshnessPolicy.isPriceInsidePlan(signal.side, livePrice, signal.stop, signal.target) &&
                SignalFreshnessPolicy.isPriceInsidePlan(signal.side, premium.markPrice, signal.stop, signal.target)
            if (!basicAccepted) {
                rejectionReasons["Stale 1m candle / moved entry / missing Futures mark"] =
                    (rejectionReasons["Stale 1m candle / moved entry / missing Futures mark"] ?: 0) + 1
                continue
            }

            val slipRate = NetProfitPolicy.effectiveSlippageRate(signal.spreadPct) ?: continue
            val entryFill = if (signal.side == "LONG") livePrice!! * (1.0 + slipRate)
                else livePrice!! * (1.0 - slipRate)
            val target = NetProfitPolicy.marketPriceForNetTarget(
                signal.side, entryFill, signal.targetNetPct, NetProfitPolicy.FEE_PER_SIDE_RATE, slipRate
            ) ?: continue
            val stopPct = abs(entryFill - signal.stop) / entryFill * 100.0
            val rewardPct = abs(target - entryFill) / entryFill * 100.0
            val stopOnCorrectSide = if (signal.side == "LONG") signal.stop < entryFill else signal.stop > entryFill
            if (!stopOnCorrectSide || !stopPct.isFinite() || stopPct !in 0.08..0.65 ||
                !rewardPct.isFinite() || rewardPct / stopPct < 1.25) {
                rejectionReasons["Live entry no longer fits structural risk/reward"] =
                    (rejectionReasons["Live entry no longer fits structural risk/reward"] ?: 0) + 1
                continue
            }

            val oiChange = runCatching { fetchOpenInterestChange5m(signal.symbol) }.getOrNull()
            val takerRatio = runCatching { fetchTakerBuySellRatio(signal.symbol) }.getOrNull()
            verified.add(signal.copy(
                entry = livePrice!!,
                executionPrice = livePrice!!,
                target = target,
                stopPct = stopPct,
                markPrice = premium!!.markPrice,
                indexPrice = premium!!.indexPrice,
                fundingRate = premium.fundingRate,
                nextFundingTimeMs = premium.nextFundingTimeMs,
                openInterestChange5mPct = oiChange,
                takerBuySellRatio = takerRatio
            ))
            if (verified.size >= 7) break
        }
        prices.putAll(livePrices)
        val trackedSymbols = ranked.take(250).map { it.optString("symbol") }.toSet()
        val trackedPremiums = allPremiums.filterKeys { it in trackedSymbols }
        ScanResult(verified, prices, allowed.size, analysedCount, rejectionReasons, trackedPremiums)
    }

    private fun closedCandles(raw: JSONArray): JSONArray {
        val out = JSONArray()
        val now = System.currentTimeMillis()
        for (i in 0 until raw.length()) {
            val candle = raw.optJSONArray(i) ?: continue
            val closeTime = candle.optLong(6, 0L)
            if (SignalFreshnessPolicy.isCandleClosed(closeTime, now)) out.put(candle)
        }
        return out
    }

    private fun buildFiveMinuteSignal(symbol: String, k1: JSONArray, k5: JSONArray, spreadPct: Double): Signal? {
        if (k1.length() < 60 || k5.length() < 30) return null
        val oneMinute = (0 until k1.length()).map { i ->
            val k = k1.getJSONArray(i)
            OhlcCandle(k.getDouble(1), k.getDouble(2), k.getDouble(3), k.getDouble(4), k.getDouble(5))
        }
        val fiveMinute = (0 until k5.length()).map { i ->
            val k = k5.getJSONArray(i)
            OhlcCandle(k.getDouble(1), k.getDouble(2), k.getDouble(3), k.getDouble(4), k.getDouble(5))
        }
        val plan = NextFiveMinuteIntelligence.analyze(oneMinute, fiveMinute, spreadPct) ?: return null
        val closeTime = k1.getJSONArray(k1.length() - 1).optLong(6, 0L)
        if (!SignalFreshnessPolicy.isCandleClosed(closeTime, System.currentTimeMillis())) return null
        return Signal(
            symbol = symbol,
            side = plan.side,
            score = plan.score,
            entry = plan.entry,
            target = plan.target,
            stop = plan.stop,
            stopPct = plan.stopPct,
            reason = plan.reason,
            mlSide = "DISABLED · TECHNICAL ONLY",
            mlConfidence = 0.0,
            pullbackEntry = plan.pullbackEntry,
            confirmationPrice = plan.confirmationPrice,
            rangeLow = plan.rangeLow,
            rangeHigh = plan.rangeHigh,
            rangeHorizonMinutes = 5,
            executionPrice = plan.entry,
            sourceCandleCloseTimeMs = closeTime,
            spreadPct = plan.spreadPct,
            targetNetPct = plan.targetNetPct
        )
    }

    private fun ema(v: List<Double>, period: Int): Double {
        if (v.size < period) return 0.0
        val k = 2.0 / (period + 1.0)
        var e = v.take(period).average()
        for (i in period until v.size) e = v[i] * k + e * (1.0 - k)
        return e
    }
    private fun rsiSeries(v: List<Double>, period: Int = 14): List<Double> {
        if (v.size <= period) return emptyList()
        return (period until v.size).map { end ->
            var gain = 0.0; var loss = 0.0
            for (i in end - period + 1..end) {
                val d = v[i] - v[i - 1]
                if (d > 0) gain += d else loss -= d
            }
            if (loss == 0.0) 100.0 else {
                val rs = (gain / period) / (loss / period)
                100.0 - 100.0 / (1.0 + rs)
            }
        }
    }
    private fun rsi(v: List<Double>, period: Int = 14): Double =
        rsiSeries(v, period).lastOrNull() ?: 50.0
    private fun atr(k: JSONArray, period: Int = 14): Double {
        var sum = 0.0
        for (i in k.length() - period until k.length()) {
            val now = k.getJSONArray(i)
            val prev = k.getJSONArray(i - 1)
            val high = now.getDouble(2); val low = now.getDouble(3); val pc = prev.getDouble(4)
            sum += max(high - low, max(abs(high - pc), abs(low - pc)))
        }
        return sum / period
    }
}

private class PaperEngine(context: Context) {
    private val prefs = context.getSharedPreferences("spled_paper_v1", Context.MODE_PRIVATE)
    private val processedSignalKeys = LinkedHashSet<String>().apply {
        prefs.getString("processed_signal_keys", "").orEmpty().lineSequence()
            .filter { it.isNotBlank() }.toList().takeLast(2_000).forEach { add(it) }
    }
    var positions by mutableStateOf(loadPositions())
        private set
    var history by mutableStateOf(loadHistory())
        private set
    var tradesToday by mutableIntStateOf(prefs.getInt("tradesToday", 0))
        private set

    private fun loadPositions(): List<PaperPosition> = runCatching {
        val a = JSONArray(prefs.getString("positions", "[]"))
        (0 until a.length()).map { val o = a.getJSONObject(it); PaperPosition(
            o.getString("id"),o.getInt("slot"),o.getString("symbol"),o.getString("side"),
            o.getDouble("entry"),o.getDouble("qty"),o.getDouble("exposure"),o.getDouble("collateral"),
            o.getDouble("risk"),o.getDouble("stop"),o.getDouble("target"),o.getLong("opened"),
            o.getDouble("entryCost"),o.getDouble("fee"),o.getDouble("slip"),
            o.getDouble("last"),o.getDouble("peak"),o.optBoolean("targetReached")) }
    }.getOrDefault(emptyList())

    private fun loadHistory(): List<ClosedTrade> = runCatching {
        val a = JSONArray(prefs.getString("history", "[]"))
        (0 until a.length()).map { val o = a.getJSONObject(it); ClosedTrade(
            o.getString("symbol"),o.getString("side"),o.getDouble("entry"),o.getDouble("exit"),
            o.getDouble("pnl"),o.getString("reason"),o.getLong("closed")) }
    }.getOrDefault(emptyList())

    fun reloadFromDisk() {
        positions = loadPositions()
        history = loadHistory()
        tradesToday = prefs.getInt("tradesToday", 0)
    }

    private fun persist() {
        val p = JSONArray()
        positions.forEach { x -> p.put(JSONObject().put("id",x.id).put("slot",x.slot).put("symbol",x.symbol)
            .put("side",x.side).put("entry",x.entry).put("qty",x.qty).put("exposure",x.exposureInr)
            .put("collateral",x.collateralInr).put("risk",x.riskInr).put("stop",x.stop).put("target",x.target)
            .put("opened",x.openedAt).put("entryCost",x.entryCost).put("fee",x.feeRate).put("slip",x.slipRate)
            .put("last",x.lastPrice).put("peak",x.peakPrice).put("targetReached",x.targetReached)) }
        val h = JSONArray()
        history.take(300).forEach { x -> h.put(JSONObject().put("symbol",x.symbol).put("side",x.side)
            .put("entry",x.entry).put("exit",x.exit).put("pnl",x.pnl).put("reason",x.reason).put("closed",x.closedAt)) }
        prefs.edit().putString("positions",p.toString()).putString("history",h.toString())
            .putInt("tradesToday",tradesToday)
            .putString("processed_signal_keys", processedSignalKeys.toList().takeLast(2_000).joinToString("\n"))
            .apply()
    }

    fun updatePrices(prices: Map<String, Double>) {
        positions = positions.map { p -> p.copy(lastPrice = prices[p.symbol] ?: p.lastPrice) }
        manage()
        persist()
    }

    fun enter(signals: List<Signal>) {
        val used = positions.map { it.symbol }.toMutableSet()
        val current = positions.toMutableList()
        val aggregateRiskLimit = START_CAPITAL * MAX_AGGREGATE_RISK_FRACTION
        val singleTradeRiskLimit = START_CAPITAL * MAX_SINGLE_TRADE_RISK_FRACTION
        for (s in signals) {
            if (current.size >= MAX_OPEN_POSITIONS) break
            val signalKey = SignalFreshnessPolicy.signalKey(s.symbol, s.sourceCandleCloseTimeMs) ?: continue
            if (signalKey in processedSignalKeys || s.score < 60.0 || s.symbol in used) continue
            val slot = (1..MAX_OPEN_POSITIONS).firstOrNull { n -> current.none { it.slot == n } } ?: break
            val fee = NetProfitPolicy.FEE_PER_SIDE_RATE
            val slip = NetProfitPolicy.effectiveSlippageRate(s.spreadPct) ?: continue
            val exposure = SLOT_CAP
            val collateral = exposure
            val entry = if (s.side == "LONG") s.executionPrice * (1.0 + slip) else s.executionPrice * (1.0 - slip)
            val target = NetProfitPolicy.marketPriceForNetTarget(
                s.side, entry, s.targetNetPct, fee, slip
            ) ?: continue
            val qty = exposure / (entry * FX_USDT_INR_ESTIMATE)
            val structuralRisk = SignalFreshnessPolicy.riskAmount(entry, s.stop, s.side, qty) ?: continue
            val adverseStopFill = if (s.side == "LONG") s.stop * (1.0 - slip) else s.stop * (1.0 + slip)
            val lossDistance = if (s.side == "LONG") entry - adverseStopFill else adverseStopFill - entry
            if (!lossDistance.isFinite() || lossDistance <= 0.0) continue
            val stopExitFee = adverseStopFill * qty * FX_USDT_INR_ESTIMATE * fee
            val risk = lossDistance * qty * FX_USDT_INR_ESTIMATE + exposure * fee + stopExitFee
            if (!risk.isFinite() || risk > singleTradeRiskLimit) continue
            if (current.sumOf { it.riskInr } + risk > aggregateRiskLimit) continue
            current.add(PaperPosition(UUID.randomUUID().toString(),slot,s.symbol,s.side,entry,qty,exposure,
                collateral,risk,s.stop,target,System.currentTimeMillis(),exposure*fee,fee,slip,
                s.markPrice,s.markPrice,false))
            used.add(s.symbol)
            processedSignalKeys.add(signalKey)
            tradesToday++
        }
        positions = current
        persist()
    }

    private fun mark(p: PaperPosition): Double {
        val estimatedExit = if (p.side == "LONG") p.lastPrice * (1.0 - p.slipRate)
            else p.lastPrice * (1.0 + p.slipRate)
        val gross = (if (p.side == "LONG") estimatedExit - p.entry else p.entry - estimatedExit) *
            p.qty * FX_USDT_INR_ESTIMATE
        val exitNotionalInr = estimatedExit * p.qty * FX_USDT_INR_ESTIMATE
        val exitFee = exitNotionalInr * p.feeRate
        return gross - p.entryCost - exitFee
    }

    private fun manage() {
        val survivors = mutableListOf<PaperPosition>()
        val closed = mutableListOf<ClosedTrade>()
        for (p in positions) {
            val peak = if (p.side == "LONG") max(p.peakPrice, p.lastPrice) else min(p.peakPrice, p.lastPrice)
            val targetHit = if (p.side == "LONG") p.lastPrice >= p.target else p.lastPrice <= p.target
            val stopHit = if (p.side == "LONG") p.lastPrice <= p.stop else p.lastPrice >= p.stop
            val updated = p.copy(peakPrice = peak, targetReached = p.targetReached || targetHit)
            val netNow = mark(updated)
            val reason = when {
                stopHit -> "Protective structural stop · invalidation"
                targetHit && netNow > 0.0 -> "Net take-profit target reached"
                else -> null
            }
            if (reason != null) {
                val exit = if (updated.side == "LONG") updated.lastPrice * (1.0 - updated.slipRate)
                    else updated.lastPrice * (1.0 + updated.slipRate)
                val gross = (if (updated.side == "LONG") exit - updated.entry else updated.entry - exit) *
                    updated.qty * FX_USDT_INR_ESTIMATE
                val exitNotional = exit * updated.qty * FX_USDT_INR_ESTIMATE
                val exitFee = exitNotional * updated.feeRate
                closed.add(ClosedTrade(updated.symbol,updated.side,updated.entry,exit,
                    gross - updated.entryCost - exitFee,reason,System.currentTimeMillis()))
            } else {
                survivors.add(updated)
            }
        }
        if (closed.isNotEmpty()) history = (closed.reversed() + history).take(300)
        positions = survivors
    }

        fun close(p: PaperPosition) {
        val exit = if (p.side == "LONG") p.lastPrice * (1.0 - p.slipRate)
            else p.lastPrice * (1.0 + p.slipRate)
        val pnl = mark(p)
        history = listOf(ClosedTrade(p.symbol,p.side,p.entry,exit,pnl,"Manual paper close",System.currentTimeMillis())) + history
        positions = positions.filterNot { it.id == p.id }
        persist()
    }
    fun unrealised(): Double = positions.sumOf { mark(it) }
    fun realised(): Double = history.sumOf { it.pnl }
    fun dailyPnl(): Double {
        val start = java.text.SimpleDateFormat("yyyyMMdd",Locale.US).format(Date())
        return history.filter { java.text.SimpleDateFormat("yyyyMMdd",Locale.US).format(Date(it.closedAt)) == start }.sumOf { it.pnl } + unrealised()
    }
    fun openRisk(): Double = positions.sumOf { it.riskInr }
    fun reset() { positions = emptyList(); history = emptyList(); tradesToday = 0; processedSignalKeys.clear(); persist() }
}

/** Real Android foreground worker for VIRTUAL paper trading. No exchange orders or credentials. */
class TradingForegroundService : Service() {
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var worker: kotlinx.coroutines.Job? = null
    private lateinit var paper: PaperEngine
    private var tickerSocket: WebSocket? = null
    private var tickerReconnectJob: kotlinx.coroutines.Job? = null
    @Volatile private var lastTickerAt: Long = 0L
    @Volatile private var lastTickerConnectAttemptAt: Long = 0L
    @Volatile private var tickerRetryDelayMs: Long = 5_000L
    @Volatile private var tickerSymbols: List<String> = emptyList()
    private val liveContractPrices = ConcurrentHashMap<String, Double>()
    private val liveFuturesPremiums = ConcurrentHashMap<String, FuturesPremium>()
    @Volatile private var lastPricePersistAt: Long = 0L
    @Volatile private var lastPremiumPersistAt: Long = 0L

    override fun onCreate() {
        super.onCreate()
        paper = PaperEngine(this)
        createChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            worker?.cancel()
            tickerReconnectJob?.cancel()
            tickerSocket?.close(1000, "User paused")
            tickerSocket = null
            getSharedPreferences("spled_bg_status", MODE_PRIVATE).edit().putBoolean("running", false).apply()
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        getSharedPreferences("spled_bg_status", MODE_PRIVATE).edit().putBoolean("running", true).apply()
        startForeground(NOTIFICATION_ID, notification("Starting virtual market scan…"))
        if (worker?.isActive != true) {
            worker = serviceScope.launch {
                MlModel.status = "ML disabled · technical-only engine"
                while (kotlinx.coroutines.currentCoroutineContext().isActive) {
                    try {
                        val result = BinancePublic.scan { universe ->
                            val chartSymbol = getSharedPreferences("spled_bg_status", MODE_PRIVATE)
                                .getString("chart_symbol", "BTCUSDT") ?: "BTCUSDT"
                            startTickerMonitor((paper.positions.map { it.symbol } + chartSymbol + universe.keys.toList()).distinct())
                        }
                        paper.updatePrices(result.futuresPremiums.mapValues { it.value.markPrice })
                        paper.enter(result.signals)
                        val chartSymbol = getSharedPreferences("spled_bg_status", MODE_PRIVATE)
                            .getString("chart_symbol", "BTCUSDT") ?: "BTCUSDT"
                        startTickerMonitor((paper.positions.map { it.symbol } + chartSymbol + result.prices.keys).distinct())
                        val note = "Virtual active · ${result.discovered} eligible · ${result.analysed} analysed · ${result.signals.size} fresh signals · ${paper.positions.size}/$MAX_OPEN_POSITIONS positions · protective stops on"
                        getSharedPreferences("spled_bg_status", MODE_PRIVATE).edit()
                            .putString("status", note).putLong("updated", System.currentTimeMillis())
                            .putInt("discovered", result.discovered).putInt("analysed", result.analysed)
                            .putLong("scan_updated", System.currentTimeMillis()).putBoolean("running", true).apply()
                        val nm = getSystemService(NotificationManager::class.java)
                        nm.notify(NOTIFICATION_ID, notification(note))
                    } catch (e: Exception) {
                        val note = "Background scan error · ${e.message?.take(90) ?: "network issue"}"
                        getSharedPreferences("spled_bg_status", MODE_PRIVATE).edit().putString("status", note).putLong("updated", System.currentTimeMillis()).putBoolean("running", true).apply()
                        getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, notification(note))
                    }
                    kotlinx.coroutines.delay(60_000L)
                }
            }
        }
        return START_STICKY
    }

    /** Maintains the ticker stream with a bounded reconnect backoff; avoids cancelling a healthy
     * socket repeatedly while its first market tick is still arriving. */
    private fun startTickerMonitor(symbols: List<String>) {
        val nextSymbols = symbols.distinct().take(250)
        if (nextSymbols == tickerSymbols && tickerReconnectJob?.isActive == true) return
        tickerSymbols = nextSymbols
        tickerReconnectJob?.cancel()
        tickerSocket?.cancel()
        lastTickerAt = 0L
        lastTickerConnectAttemptAt = 0L
        tickerRetryDelayMs = 5_000L
        if (tickerSymbols.isEmpty()) return
        tickerReconnectJob = serviceScope.launch {
            while (kotlinx.coroutines.currentCoroutineContext().isActive) {
                val now = System.currentTimeMillis()
                val stale = lastTickerAt == 0L || now - lastTickerAt > 30_000L
                val retryReady = lastTickerConnectAttemptAt == 0L ||
                    now - lastTickerConnectAttemptAt >= tickerRetryDelayMs
                if (stale && retryReady) {
                    lastTickerConnectAttemptAt = now
                    lastTickerAt = now // grace window while the socket opens and its first tick arrives
                    tickerSocket?.cancel()
                    tickerSocket = BinancePublic.connectTickerStream(
                        tickerSymbols,
                        onPrice = { symbol, price ->
                            val now = System.currentTimeMillis()
                            lastTickerAt = now
                            tickerRetryDelayMs = 5_000L
                            liveContractPrices[symbol] = price
                            if (now - lastPricePersistAt >= 1_000L) {
                                lastPricePersistAt = now
                                val payload = JSONObject()
                                liveContractPrices.forEach { (key, value) -> payload.put(key, value) }
                                getSharedPreferences("spled_bg_status", MODE_PRIVATE).edit()
                                    .putString("live_prices", payload.toString())
                                    .putLong("last_tick", now)
                                    .putString("ticker_state", "USDⓈ-M · contract last-price stream")
                                    .apply()
                            }
                        },
                        onMarkData = { symbol, premium ->
                            val now = System.currentTimeMillis()
                            lastTickerAt = now
                            tickerRetryDelayMs = 5_000L
                            liveFuturesPremiums[symbol] = premium
                            if (paper.positions.any { it.symbol == symbol }) {
                                paper.updatePrices(mapOf(symbol to premium.markPrice))
                            }
                            if (now - lastPremiumPersistAt >= 1_000L) {
                                lastPremiumPersistAt = now
                                val payload = JSONObject()
                                liveFuturesPremiums.forEach { (key, value) ->
                                    payload.put(key, JSONObject()
                                        .put("markPrice", value.markPrice)
                                        .put("indexPrice", value.indexPrice)
                                        .put("fundingRate", value.fundingRate)
                                        .put("nextFundingTime", value.nextFundingTimeMs)
                                        .put("updatedAt", value.updatedAt))
                                }
                                getSharedPreferences("spled_bg_status", MODE_PRIVATE).edit()
                                    .putString("futures_premium", payload.toString())
                                    .putLong("last_tick", now)
                                    .putString("ticker_state", "USDⓈ-M · contract + mark price live")
                                    .apply()
                            }
                        },
                        onState = { state ->
                            if (state.contains("WebSocket connected")) {
                                lastTickerAt = System.currentTimeMillis()
                                tickerRetryDelayMs = 5_000L
                            } else if (state.startsWith("WebSocket error") || state == "WebSocket reconnecting") {
                                lastTickerAt = 0L
                                tickerRetryDelayMs = (tickerRetryDelayMs * 2L).coerceAtMost(60_000L)
                            }
                            getSharedPreferences("spled_bg_status", MODE_PRIVATE).edit()
                                .putString("ticker_state", state).apply()
                        }
                    )
                }
                kotlinx.coroutines.delay(2_000L)
            }
        }
    }

    private fun createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(CHANNEL_ID, "SPLED Paper Trading", NotificationManager.IMPORTANCE_LOW)
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
    }

    private fun notification(message: String): Notification = NotificationCompat.Builder(this, CHANNEL_ID)
        .setSmallIcon(android.R.drawable.stat_notify_sync).setContentTitle("SPLED TRADING · VIRTUAL")
        .setContentText(message).setStyle(NotificationCompat.BigTextStyle().bigText(message))
        .setOngoing(true).setOnlyAlertOnce(true).build()

    override fun onDestroy() { tickerReconnectJob?.cancel(); tickerSocket?.close(1000, "Service stopped"); worker?.cancel(); serviceScope.cancel(); super.onDestroy() }
    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        const val ACTION_START = "com.spledtrading.app.BG_START"
        const val ACTION_STOP = "com.spledtrading.app.BG_STOP"
        private const val CHANNEL_ID = "spled_paper_background"
        private const val NOTIFICATION_ID = 2501
    }
}

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val engine = PaperEngine(this)
        MlModel.status = "ML disabled · technical-only engine"
        setContent { SpledApp(engine) }
    }
}

@Composable
private fun SpledApp(engine: PaperEngine) {
    val context = LocalContext.current
    var signals by remember { mutableStateOf(emptyList<Signal>()) }
    var apiStatus by remember { mutableStateOf("Not connected") }
    var status by remember { mutableStateOf("Ready · Scan public Binance market data") }
    var discovered by remember { mutableIntStateOf(0) }
    var analysed by remember { mutableIntStateOf(0) }
    var trackedSymbols by remember { mutableStateOf(emptyList<String>()) }
    var livePrices by remember { mutableStateOf(emptyMap<String, Double>()) }
    var futuresPremiums by remember { mutableStateOf(emptyMap<String, FuturesPremium>()) }
    var tickerState by remember { mutableStateOf("USDⓈ-M ticker waiting for scan") }
    var updated by remember { mutableStateOf("—") }
    var running by remember { mutableStateOf(false) }
    var scanning by remember { mutableStateOf(false) }
    var reconnectRequested by remember { mutableStateOf(false) }
    var showHistory by remember { mutableStateOf(false) }
    var mode by remember { mutableStateOf("VIRTUAL") }
    var selectedSymbol by remember { mutableStateOf("BTCUSDT") }
    var interval by remember { mutableStateOf("5m") }
    var candles by remember { mutableStateOf(emptyList<OhlcCandle>()) }
    var chartError by remember { mutableStateOf("") }
    var rejectionReasons by remember { mutableStateOf(emptyMap<String, Int>()) }
    var backtestSummary by remember { mutableStateOf<BacktestSummary?>(null) }
    var backtestBusy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    var selectedPage by remember { mutableIntStateOf(0) }

    suspend fun loadChart() {
        try {
            chartError = ""
            candles = BinancePublic.fetchCandles(selectedSymbol, interval)
        } catch (e: Exception) {
            chartError = e.message?.take(100) ?: "Chart data unavailable"
        }
    }

    suspend fun doScan() {
        if (scanning) return
        scanning = true
        status = "Fetching Binance USDⓈ-M Futures market data…"
        try {
            val result = BinancePublic.scan()
            signals = result.signals
            futuresPremiums = result.futuresPremiums
            discovered = result.discovered
            analysed = result.analysed
            rejectionReasons = result.rejectionReasons
            trackedSymbols = result.prices.keys.toList()
            engine.updatePrices(result.futuresPremiums.mapValues { it.value.markPrice })
            if (running && mode == "VIRTUAL") engine.enter(signals)
            apiStatus = "Connected · USDⓈ-M perpetual public data"
            updated = SimpleDateFormat("HH:mm:ss",Locale.getDefault()).format(Date())
            status = "${signals.size} qualifying signals · ${if (running) "Auto paper active" else "Paused"}"
        } catch (e: Exception) {
            apiStatus = "Connection error"
            status = e.message?.take(160) ?: "Market data request failed"
        } finally { scanning = false }
    }

    // Background auto-trading is owned by TradingForegroundService, not the Compose lifecycle.

    // Reflect state written by the foreground service while this screen is open.
    LaunchedEffect(Unit) {
        while (true) {
            engine.reloadFromDisk()
            val bgPrefs = context.getSharedPreferences("spled_bg_status", Context.MODE_PRIVATE)
            running = bgPrefs.getBoolean("running", false)
            tickerState = bgPrefs.getString("ticker_state", tickerState) ?: tickerState
            val priceJson = runCatching { JSONObject(bgPrefs.getString("live_prices", "{}") ?: "{}") }.getOrNull()
            if (priceJson != null) {
                val next = mutableMapOf<String, Double>()
                priceJson.keys().forEach { key -> priceJson.optDouble(key).takeIf { it > 0.0 && it.isFinite() }?.let { next[key] = it } }
                if (next.isNotEmpty()) livePrices = next
            }
            val premiumJson = runCatching {
                JSONObject(bgPrefs.getString("futures_premium", "{}") ?: "{}")
            }.getOrNull()
            if (premiumJson != null) {
                val nextPremiums = mutableMapOf<String, FuturesPremium>()
                premiumJson.keys().forEach { key ->
                    val value = premiumJson.optJSONObject(key) ?: return@forEach
                    val mark = value.optDouble("markPrice", Double.NaN)
                    val index = value.optDouble("indexPrice", Double.NaN)
                    val funding = value.optDouble("fundingRate", Double.NaN)
                    val nextFunding = value.optLong("nextFundingTime", 0L)
                    if (mark.isFinite() && index.isFinite() && funding.isFinite() && nextFunding > 0L) {
                        nextPremiums[key] = FuturesPremium(mark, index, funding, nextFunding, value.optLong("updatedAt"))
                    }
                }
                if (nextPremiums.isNotEmpty()) futuresPremiums = nextPremiums
            }
            val liveTickAt = bgPrefs.getLong("last_tick", 0L)
            if (liveTickAt > 0L) {
                updated = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(liveTickAt))
            }
            if (running) {
                status = bgPrefs.getString("status", "Virtual background service active") ?: "Virtual background service active"
                discovered = bgPrefs.getInt("discovered", discovered)
                analysed = bgPrefs.getInt("analysed", analysed)
            }
            delay(1_000L)
        }
    }

    // Keep the user-selected chart symbol available to the service's small high-frequency mark-price set.
    LaunchedEffect(selectedSymbol) {
        context.getSharedPreferences("spled_bg_status", Context.MODE_PRIVATE).edit()
            .putString("chart_symbol", selectedSymbol).apply()
    }

    // Chart history is fetched when the symbol/timeframe changes; live ticks update its active candle.
    LaunchedEffect(selectedSymbol, interval) { loadChart() }

    MaterialTheme(colorScheme = darkColorScheme(
        primary = Gold, background = Navy, surface = Panel, onPrimary = Color.Black,
        onBackground = Color.White, onSurface = Color.White
    )) {
        Scaffold(
            containerColor = Navy,
            bottomBar = {
                NavigationBar(containerColor = Color(0xFF0D1729), contentColor = Color.White) {
                    val nav = listOf("Home", "Markets", "Portfolio", "AI Lab", "Settings")
                    val icons = listOf("⌂", "⌁", "▣", "✧", "⚙")
                    nav.forEachIndexed { index, label ->
                        NavigationBarItem(
                            selected = selectedPage == index,
                            onClick = { selectedPage = index },
                            icon = { Text(icons[index], fontSize = 19.sp, color = if (selectedPage == index) Gold else Muted) },
                            label = { Text(label, fontSize = 9.sp) },
                            colors = NavigationBarItemDefaults.colors(
                                selectedIconColor = Gold, selectedTextColor = Gold,
                                indicatorColor = Color(0xFF29364C), unselectedTextColor = Muted
                            )
                        )
                    }
                }
            }
        ) { padding ->
            Column(Modifier.fillMaxSize().padding(padding)) {
                // Compact, framed brand lockup: image itself is deliberately smaller than its frame.
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Box(
                        Modifier.size(54.dp).clip(RoundedCornerShape(15.dp))
                            .background(Color(0xFF111D31))
                            .border(1.dp, Gold.copy(alpha = .75f), RoundedCornerShape(15.dp)),
                        contentAlignment = Alignment.Center
                    ) {
                        Image(
                            painter = painterResource(id = R.drawable.spled_brand_mark),
                            contentDescription = "SPLED TRADING logo",
                            modifier = Modifier.size(35.dp).clip(RoundedCornerShape(9.dp)),
                            contentScale = ContentScale.Fit
                        )
                    }
                    Spacer(Modifier.width(11.dp))
                    Column(Modifier.weight(1f)) {
                        Text("SPLED TRADING", fontSize = 19.sp, fontWeight = FontWeight.Black, color = Color.White)
                        Text("USDⓈ-M FUTURES INTELLIGENCE · by Sampad · v2.9.1", fontSize = 9.sp, color = Gold)
                    }
                    Column(horizontalAlignment = Alignment.End) {
                        Text(if (running) "● LIVE" else "● PAUSED", color = if (running) Green else Muted, fontSize = 10.sp, fontWeight = FontWeight.Bold)
                        Text(apiStatus, color = Muted, fontSize = 8.sp, maxLines = 1)
                    }
                }
                HorizontalDivider(color = Panel2)
                androidx.compose.animation.AnimatedContent(
                    targetState = selectedPage,
                    transitionSpec = { fadeIn(tween(180)) togetherWith fadeOut(tween(120)) },
                    label = "page_transition"
                ) { page ->
                    LazyColumn(
                        modifier = Modifier.fillMaxSize().padding(horizontal = 14.dp),
                        verticalArrangement = Arrangement.spacedBy(11.dp),
                        contentPadding = PaddingValues(top = 13.dp, bottom = 20.dp)
                    ) {
                        when (page) {
                            0 -> {
                                item { PageHeading("Overview", "Your trading command centre") }
                                item {
                                    Card(colors = CardDefaults.cardColors(containerColor = Panel2), shape = RoundedCornerShape(18.dp)) {
                                        Column(Modifier.padding(14.dp)) {
                                            Text("TRADING MODE", color = Gold, fontWeight = FontWeight.Bold, fontSize = 11.sp)
                                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 8.dp)) {
                                                Button(onClick = { mode = "VIRTUAL"; running = false; context.startService(Intent(context, TradingForegroundService::class.java).setAction(TradingForegroundService.ACTION_STOP)) }, modifier = Modifier.weight(1f), colors = ButtonDefaults.buttonColors(containerColor = if (mode == "VIRTUAL") Gold else Panel)) { Text("VIRTUAL", color = if (mode == "VIRTUAL") Color.Black else Color.White) }
                                                OutlinedButton(onClick = { mode = "REAL"; running = false; context.startService(Intent(context, TradingForegroundService::class.java).setAction(TradingForegroundService.ACTION_STOP)) }, modifier = Modifier.weight(1f), colors = ButtonDefaults.outlinedButtonColors(contentColor = if (mode == "REAL") Gold else Color.White)) { Text("REAL · READ ONLY") }
                                            }
                                            Text(if (mode == "VIRTUAL") "$350,000 simulated wallet · no real orders" else "Read-only preview · real order execution is disabled", color = if (mode == "VIRTUAL") Green else Color(0xFFFFD58A), fontSize = 10.sp)
                                        }
                                    }
                                }
                                item {
                                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                        Button(onClick = { scope.launch { doScan() } }, enabled = !scanning, modifier = Modifier.weight(1f)) { Text(if (scanning) "Scanning…" else "Scan market") }
                                        Button(onClick = { if (mode == "VIRTUAL") { running = true; status = "Virtual background service starting"; val i = Intent(context, TradingForegroundService::class.java).setAction(TradingForegroundService.ACTION_START); if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(i) else context.startService(i) } else status = "Real mode is read-only" }, enabled = mode == "VIRTUAL", modifier = Modifier.weight(1f)) { Text("Start Auto") }
                                        OutlinedButton(onClick = { running = false; context.startService(Intent(context, TradingForegroundService::class.java).setAction(TradingForegroundService.ACTION_STOP)); status = "Auto paper paused" }) { Text("Pause") }
                                    }
                                }
                                item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    MetricCard("Virtual capital", if (mode == "VIRTUAL") "$350,000" else "Read only", Modifier.weight(1f))
                                    MetricCard("Simulated equity", if (mode == "VIRTUAL") usd(START_CAPITAL + engine.realised() + engine.unrealised()) else "—", Modifier.weight(1f))
                                } }
                                item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    MetricCard("Today's P&L", if (mode == "VIRTUAL") inr(engine.dailyPnl()) else "—", Modifier.weight(1f), if (mode == "VIRTUAL") engine.dailyPnl() >= 0 else null)
                                    MetricCard("Open positions", "${engine.positions.size} / 5", Modifier.weight(1f))
                                } }
                                item { ChartPanel(selectedSymbol, interval, candles, chartError, livePrices[selectedSymbol], futuresPremiums[selectedSymbol], tickerState, { interval = it }, { selectedSymbol = it }) }
                                item { SignalPanel(signals) }
                                item { Text("$status · Live price tick $updated", color = Muted, fontSize = 10.sp) }
                            }
                            1 -> {
                                item { PageHeading("Markets", "Live prices, charts and opportunities") }
                                item { ChartPanel(selectedSymbol, interval, candles, chartError, livePrices[selectedSymbol], futuresPremiums[selectedSymbol], tickerState, { interval = it }, { selectedSymbol = it }) }
                                item {
                                    PremiumCard("MARKET SCANNER", "Universe $discovered · Deep analysis $analysed · Ticker monitor ${trackedSymbols.size}") {
                                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) { Text("API status", color = Muted); Text(apiStatus, color = Green, fontSize = 11.sp) }
                                        Button(onClick = { scope.launch { doScan() } }, enabled = !scanning, modifier = Modifier.fillMaxWidth()) { Text(if (scanning) "Scanning market…" else "Run full market scan") }
                                    }
                                }
                                item { SignalPanel(signals) }
                                item { PremiumCard("REJECTION DIAGNOSTICS", "Why candidates did not qualify") {
                                    if (rejectionReasons.isEmpty()) Text("Run a scan to populate diagnostics.", color = Muted, fontSize = 11.sp)
                                    rejectionReasons.forEach { (reason, count) -> Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) { Text(reason, color = Muted, fontSize = 10.sp, modifier = Modifier.weight(1f)); Text(count.toString(), color = Color.White, fontSize = 10.sp) } }
                                } }
                            }
                            2 -> {
                                item { PageHeading("Portfolio", "Virtual positions and performance") }
                                item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { MetricCard("Realised P&L", usd(engine.realised()), Modifier.weight(1f), engine.realised() >= 0); MetricCard("Unrealised P&L", usd(engine.unrealised()), Modifier.weight(1f), engine.unrealised() >= 0) } }
                                item { PremiumCard("FIVE POSITION SLOTS", "Maximum five simultaneous virtual positions") {
                                    (1..5).forEach { slot ->
                                        val p = engine.positions.firstOrNull { it.slot == slot }
                                        Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                                            Text("%02d".format(slot), color = Gold, fontWeight = FontWeight.Bold, modifier = Modifier.width(30.dp))
                                            Column(Modifier.weight(1f)) { Text(p?.symbol ?: "Available", color = Color.White, fontWeight = FontWeight.SemiBold); Text(if (p == null) "Waiting for qualified setup" else "${p.side} · Entry ${price(p.entry)}", color = Muted, fontSize = 9.sp) }
                                            if (p != null) Text(inr(markPosition(p)), color = if (markPosition(p) >= 0) Green else Red, fontSize = 11.sp)
                                        }
                                        if (slot < 5) HorizontalDivider(color = Panel2)
                                    }
                                } }
                                item { PremiumCard("OPEN POSITIONS", "Paper positions only") {
                                    if (engine.positions.isEmpty()) Text("No open simulated positions.", color = Muted, fontSize = 11.sp)
                                    engine.positions.forEach { p ->
                                        Row(verticalAlignment = Alignment.CenterVertically) { Column(Modifier.weight(1f)) { Text("${p.symbol} · ${p.side}", color = Color.White, fontWeight = FontWeight.Bold); Text("Entry ${price(p.entry)} · Last ${price(p.lastPrice)}", color = Muted, fontSize = 10.sp) }; Text(inr(markPosition(p)), color = if (markPosition(p) >= 0) Green else Red) }
                                        Text("Exposure ${inr(p.exposureInr)} · Protective stop ${price(p.stop)} · Target ${price(p.target)} · Risk ${inr(p.riskInr)}", color = Muted, fontSize = 9.sp)
                                        TextButton(onClick = { engine.close(p) }) { Text("Close paper position", color = Gold) }
                                        HorizontalDivider(color = Panel2)
                                    }
                                } }
                                item { PremiumCard("TRADE HISTORY", "Completed virtual trades") {
                                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { TextButton(onClick = { showHistory = !showHistory }) { Text(if (showHistory) "Hide history" else "Show history") }; TextButton(onClick = { engine.reset() }) { Text("Reset wallet") } }
                                    if (showHistory) engine.history.take(50).forEach { t -> Row(Modifier.fillMaxWidth().padding(vertical = 5.dp), verticalAlignment = Alignment.CenterVertically) { Column(Modifier.weight(1f)) { Text("${t.symbol} · ${t.side}", color = Color.White, fontSize = 11.sp); Text(t.reason, color = Muted, fontSize = 9.sp) }; Text(inr(t.pnl), color = if (t.pnl >= 0) Green else Red, fontWeight = FontWeight.Bold) } }
                                } }
                            }
                            3 -> {
                                item { PageHeading("Technical Lab", "Five-minute technical signal engine") }
                                item { PremiumCard("TECHNICAL-ONLY MODE", "No ML dependency or model-generated direction") {
                                    Text("Direction requires one-minute entry timing plus completed five-minute regime confirmation.", color = Green, fontSize = 12.sp)
                                    Text("Wilder RSI 7/14 · RSI slope and divergence · EMA 9/21 · MACD histogram · VWAP · relative volume · spread and net-cost checks.", color = Muted, fontSize = 10.sp)
                                    Spacer(Modifier.height(8.dp))
                                    Text("Signals are filtered by estimated net move, live entry drift, structural stop and minimum reward/risk. No win-rate guarantee.", color = Color(0xFFFFD58A), fontSize = 10.sp)
                                } }
                                item { PremiumCard("HISTORICAL REPLAY · 15m", "Simplified exploratory strategy test") {
                                    Text("Up to 1,000 recent candles · EMA/RSI entries · estimated fees/slippage.", color = Muted, fontSize = 10.sp)
                                    Button(onClick = { scope.launch { backtestBusy = true; try { backtestSummary = BinancePublic.backtest(selectedSymbol) } catch (e: Exception) { chartError = e.message?.take(100) ?: "Backtest failed" } finally { backtestBusy = false } } }, enabled = !backtestBusy, modifier = Modifier.fillMaxWidth()) { Text(if (backtestBusy) "Running replay…" else "Run replay for $selectedSymbol") }
                                    backtestSummary?.let { b -> Text("${b.trades} trades · ${b.wins} wins / ${b.losses} losses", color = Color.White, fontSize = 11.sp); Text("Net ${"%.2f".format(b.netPct)}% · DD ${"%.2f".format(b.maxDrawdownPct)}% · PF ${"%.2f".format(b.profitFactor)}", color = if (b.netPct >= 0) Green else Red, fontSize = 11.sp) }
                                    Text("Historical replay is not walk-forward validated and does not predict future returns.", color = Muted, fontSize = 9.sp)
                                } }
                                item { SignalPanel(signals) }
                            }
                            else -> {
                                item { PageHeading("Settings", "Execution controls and app status") }
                                item { PremiumCard("EXECUTION SAFETY", "Virtual mode only · real orders disabled") {
                                    Text("Current mode: $mode", color = Color.White, fontSize = 12.sp)
                                    Text("Real account connection and real order placement are not implemented.", color = Muted, fontSize = 10.sp)
                                } }
                                item { PremiumCard("RISK CONTROLS", "USDⓈ-M perpetual paper simulation · mark-price valuation · no live orders") {
                                    Text("Maximum positions: $MAX_OPEN_POSITIONS · $50,000 notional cap per position", color = Muted, fontSize = 11.sp)
                                    Text("Protective stop uses Futures mark price · 0.5% per-trade risk ceiling · 2% aggregate open-risk ceiling. Funding shown but not yet charged in paper P&L.", color = Muted, fontSize = 10.sp)
                                } }
                                item { PremiumCard("CONNECTION & SCANNER", "Runtime diagnostics") {
                                    Text("USDⓈ-M API: $apiStatus", color = Color.White, fontSize = 11.sp)
                                    Text("Eligible: $discovered · Analysed: $analysed · Ticker monitor: ${trackedSymbols.size}", color = Muted, fontSize = 10.sp)
                                    Text("Updated: $updated", color = Muted, fontSize = 10.sp)
                                    Text(status, color = Muted, fontSize = 10.sp)
                                } }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun PageHeading(title: String, subtitle: String) {
    Column(Modifier.padding(vertical = 3.dp)) {
        Text(title, color = Color.White, fontSize = 24.sp, fontWeight = FontWeight.ExtraBold)
        Text(subtitle, color = Muted, fontSize = 11.sp)
    }
}

@Composable
private fun PremiumCard(title: String, subtitle: String, content: @Composable ColumnScope.() -> Unit) {
    Card(colors = CardDefaults.cardColors(containerColor = Panel), shape = RoundedCornerShape(18.dp), elevation = CardDefaults.cardElevation(defaultElevation = 2.dp)) {
        Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title, color = Gold, fontWeight = FontWeight.Bold, fontSize = 11.sp)
            Text(subtitle, color = Muted, fontSize = 9.sp)
            content()
        }
    }
}

@Composable
private fun ChartPanel(symbol: String, interval: String, candles: List<OhlcCandle>, error: String, livePrice: Double?, futuresPremium: FuturesPremium?, tickerState: String, onInterval: (String) -> Unit, onSymbol: (String) -> Unit) {
    PremiumCard("USDⓈ-M PERPETUAL CHART", "$symbol · Binance Futures contract OHLC") {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
            Text(symbol, color = Color.White, fontWeight = FontWeight.Bold, fontSize = 17.sp)
            Column(horizontalAlignment = Alignment.End) { Text(livePrice?.let { price(it) } ?: candles.lastOrNull()?.let { price(it.close) } ?: "Loading…", color = Green, fontWeight = FontWeight.Bold); Text(if (livePrice != null) "LIVE TICK" else tickerState, color = Muted, fontSize = 8.sp) }
        }
        futuresPremium?.let { premium ->
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Text("MARK ${price(premium.markPrice)} · INDEX ${price(premium.indexPrice)}", color = Muted, fontSize = 9.sp)
                Text("FUNDING ${"%.4f".format(premium.fundingRate * 100)}%", color = if (premium.fundingRate >= 0.0) Color(0xFFFFD58A) else Green, fontSize = 9.sp)
            }
            val premiumPct = FuturesContractPolicy.markPremiumPct(premium.markPrice, premium.indexPrice)
            Text(
                "Mark/index premium ${premiumPct?.let { "%.3f".format(it) } ?: "n/a"}% · next funding ${java.text.SimpleDateFormat("HH:mm", Locale.US).apply { timeZone = java.util.TimeZone.getTimeZone("UTC") }.format(Date(premium.nextFundingTimeMs))} UTC",
                color = Muted, fontSize = 8.sp
            )
        }
        Row(horizontalArrangement = Arrangement.spacedBy(2.dp)) { listOf("1m", "5m", "15m", "1h", "4h", "1d").forEach { tf -> TextButton(onClick = { onInterval(tf) }, contentPadding = PaddingValues(horizontal = 5.dp, vertical = 0.dp)) { Text(tf, color = if (interval == tf) Gold else Muted, fontSize = 10.sp) } } }
        CandleChart(candles)
        if (error.isNotBlank()) Text(error, color = Red, fontSize = 9.sp)
        Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) { listOf("BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT").forEach { sym -> OutlinedButton(onClick = { onSymbol(sym) }, contentPadding = PaddingValues(horizontal = 7.dp, vertical = 0.dp)) { Text(sym.removeSuffix("USDT"), fontSize = 9.sp) } } }
    }
}

@Composable
private fun SignalPanel(signals: List<Signal>) {
    PremiumCard("LIVE SIGNALS", "Next-five-minute technical ranking · closed 1m/5m candles · live spread and net-cost validation") {
        if (signals.isEmpty()) Text("No setup passed the ranking threshold. Waiting is a valid decision.", color = Muted, fontSize = 11.sp)
        signals.take(20).forEach { signal ->
            Column(Modifier.fillMaxWidth().padding(vertical = 9.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) { Text(signal.symbol, color = Color.White, fontWeight = FontWeight.Bold); Text(signal.reason, color = Muted, fontSize = 9.sp, maxLines = 3) }
                    Column(horizontalAlignment = Alignment.End) { Text(signal.side, color = if (signal.side == "LONG") Green else Color(0xFFFF9C76), fontWeight = FontWeight.Bold); Text("${signal.score.toInt()}/99", color = Gold, fontSize = 10.sp) }
                }
                Text("EXPECTED ${signal.rangeHorizonMinutes}m WORKING RANGE", color = Gold, fontSize = 10.sp, fontWeight = FontWeight.Bold)
                Text("${price(signal.rangeLow)}  —  ${price(signal.rangeHigh)}", color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                Text("Signal reference ${price(signal.entry)} · contract fill ${price(signal.executionPrice)} · mark ${price(signal.markPrice)}", color = Muted, fontSize = 9.sp)
                val oiText = signal.openInterestChange5mPct?.let { "OI 5m ${if (it >= 0) "+" else ""}${"%.2f".format(it)}%" } ?: "OI 5m n/a"
                val takerText = signal.takerBuySellRatio?.let { "Taker buy/sell ${"%.2f".format(it)}x" } ?: "Taker flow n/a"
                Text("$oiText · $takerText · Funding ${"%.4f".format(signal.fundingRate * 100)}%", color = Muted, fontSize = 8.sp)
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Column(Modifier.weight(1f)) { Text(if (signal.side == "LONG") "WAIT FOR DIP" else "WAIT FOR RISE", color = Gold, fontSize = 9.sp); Text(price(signal.pullbackEntry), color = Color.White, fontSize = 11.sp) }
                    Column(Modifier.weight(1f)) { Text(if (signal.side == "LONG") "CONFIRM ABOVE" else "CONFIRM BELOW", color = Green, fontSize = 9.sp); Text(price(signal.confirmationPrice), color = Color.White, fontSize = 11.sp) }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Column(Modifier.weight(1f)) { Text("NET TARGET ${"%.2f".format(signal.targetNetPct)}%", color = Green, fontSize = 9.sp); Text(price(signal.target), color = Color.White, fontSize = 11.sp) }
                    Column(Modifier.weight(1f)) { Text("INVALIDATION / STOP", color = Red, fontSize = 9.sp); Text(price(signal.stop), color = Color.White, fontSize = 11.sp) }
                }
                Text("5m ATR working range · net target after fee/slippage model · not a win probability", color = Muted, fontSize = 8.sp)
            }
            HorizontalDivider(color = Panel2)
        }
    }
}

@Composable
private fun CandleChart(data: List<OhlcCandle>) {
    if (data.isEmpty()) {
        Box(Modifier.fillMaxWidth().height(190.dp).background(Color(0xFF0D1526), RoundedCornerShape(10.dp)), contentAlignment=Alignment.Center) {
            Text("Loading Binance candles…", color=Muted, fontSize=11.sp)
        }
        return
    }
    val minPrice = data.minOf { it.low }
    val maxPrice = data.maxOf { it.high }
    val range = (maxPrice-minPrice).coerceAtLeast(maxPrice*0.0001)
    Canvas(Modifier.fillMaxWidth().height(190.dp).background(Color(0xFF0D1526), RoundedCornerShape(10.dp)).padding(8.dp)) {
        val h = size.height - 8f
        val step = size.width / data.size
        data.forEachIndexed { i, candle ->
            val x = step * (i + .5f)
            fun y(v: Double): Float = (h - ((v-minPrice)/range*h)).toFloat()
            val c = if(candle.close >= candle.open) Green else Red
            drawLine(c, Offset(x,y(candle.high)), Offset(x,y(candle.low)), strokeWidth=1.5f)
            drawLine(c, Offset(x,y(candle.open)), Offset(x,y(candle.close)), strokeWidth=max(3f,step*.62f), cap=StrokeCap.Square)
        }
    }
}

@Composable
private fun MetricCard(label:String,value:String,modifier:Modifier=Modifier,positive:Boolean?=null) {
    Card(modifier=modifier,colors=CardDefaults.cardColors(containerColor=Panel)) {
        Column(Modifier.padding(12.dp)) {
            Text(label,fontSize=10.sp,color=Muted)
            Text(value,fontSize=18.sp,fontWeight=FontWeight.Bold,
                color=when(positive){true->Green;false->Red;else->Color.White})
        }
    }
}
private fun inr(n:Double):String = "$"+DecimalFormat("#,##0.00").format(n)
private fun usd(n:Double):String = "$"+DecimalFormat("#,##0.00").format(n)
private fun price(n:Double):String = DecimalFormat("0.########").format(n)
private fun markPosition(p:PaperPosition):Double {
    val netPct = NetProfitPolicy.netReturnPct(p.side, p.entry, p.lastPrice, p.feeRate, p.slipRate) ?: return 0.0
    return p.exposureInr * netPct / 100.0
}
