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
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.sync.withPermit
import org.json.JSONArray
import org.json.JSONObject
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.util.concurrent.TimeUnit
import java.io.File
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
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
private const val USDT_TO_USD_ESTIMATE = 1.0
private const val MAX_OPEN_POSITIONS = 5

data class OhlcCandle(
    val open: Double, val high: Double, val low: Double, val close: Double, val volume: Double,
    val takerBuyVolume: Double? = null,
    /** Binance kline close timestamp in exchange milliseconds. */
    val closeTimeMs: Long = 0L
)
data class Signal(
    val symbol: String, val side: String, val score: Double,
    /** Original timeframe-specific technical score before context-only ranking adjustments. */
    val baseScore: Double = score,
    /** Single fixed executable entry, including current bid/ask and residual slippage. */
    val entry: Double,
    val target: Double,
    val stop: Double,
    val stopPct: Double,
    val targetGrossPct: Double,
    val reason: String,
    val sourceCandleCloseTimeMs: Long = 0L,
    val markPrice: Double = entry,
    val indexPrice: Double = entry,
    val fundingRate: Double = 0.0,
    val nextFundingTimeMs: Long = 0L,
    val spreadPct: Double = 0.0,
    val targetNetPct: Double = NetProfitPolicy.MIN_NET_PROFIT_PCT,
    val timeframeMinutes: Int = 5,
    val expectedMovePerMinutePct: Double = 0.0,
    val estimatedMinutesToTarget: Double = Double.NaN,
    val speedLabel: String = "—",
    val rankingScore: Double = score,
    val netRewardRisk: Double = 0.0,
    val setupType: PriceSetupType = PriceSetupType.MOMENTUM_CONTINUATION
)
data class PaperPosition(
    val id: String, val slot: Int, val symbol: String, val side: String,
    val entry: Double, val qty: Double, val exposureUsdt: Double, val collateralUsdt: Double,
    val riskUsdt: Double, val stop: Double, val target: Double, val openedAt: Long,
    val entryCost: Double, val feeRate: Double, val slipRate: Double,
    var lastPrice: Double, var peakPrice: Double, var minimumProfitArmed: Boolean = false,
    val strategyEpoch: String = StrategyEpoch.LEGACY_ID,
    val nextFundingTimeMs: Long = 0L,
    val lastFundingSettledAtMs: Long = 0L,
    val fundingPnlUsdt: Double = 0.0,
    val timeframeMinutes: Int = 5,
    val estimatedMinutesToTarget: Double = 0.0
)
data class ClosedTrade(
    val symbol: String, val side: String, val entry: Double, val exit: Double,
    val pnl: Double, val reason: String, val closedAt: Long,
    /** Opening timestamp and notional are required for version-scoped validation metrics. */
    val openedAt: Long = 0L,
    val notionalUsdt: Double = 0.0,
    val strategyEpoch: String = StrategyEpoch.LEGACY_ID,
    val fundingPnlUsdt: Double = 0.0,
    val lastFundingSettledAtMs: Long = 0L,
    val nextFundingTimeMs: Long = 0L,
    val timeframeMinutes: Int = 5,
    val estimatedMinutesToTarget: Double = 0.0
)
data class FuturesPremium(
    val markPrice: Double,
    val indexPrice: Double,
    val fundingRate: Double,
    val nextFundingTimeMs: Long,
    val updatedAt: Long
)
private data class LiveTickerPrice(val price: Double, val updatedAtMs: Long)
data class ScanFunnel(
    val eligibleContracts: Int = 0,
    val fiveMinuteBarsAnalysed: Int = 0,
    val oneMinuteBarsAnalysed: Int = 0,
    val fiveMinutePlans: Int = 0,
    val oneMinutePlans: Int = 0,
    val uniqueSetups: Int = 0,
    val liveExecutableSetups: Int = 0,
    val publishedSignals: Int = 0
)
data class ScanResult(
    val signals: List<Signal>, val prices: Map<String, Double>,
    val discovered: Int, val analysed: Int, val rejectionReasons: Map<String, Int>,
    val futuresPremiums: Map<String, FuturesPremium> = emptyMap(),
    val funnel: ScanFunnel = ScanFunnel()
)
private object BinancePublic {
    private class BinanceRateLimitException(code: Int, body: String) :
        IllegalStateException("Binance rate limited the scanner (HTTP $code). Back off before retrying. $body")

    private val scanMutex = Mutex()
    class ScanAlreadyRunningException : IllegalStateException("A market scan is already running in the background. Check the current scan progress on the Markets tab.")
    // 2.9.3 audit: inspect the complete ranked universe while keeping Binance request pressure bounded.
    private const val MAX_DEEP_ANALYSIS_SYMBOLS = 500
    private const val MAX_CONCURRENT_SYMBOL_ANALYSIS = 12
    private const val MAX_ADVANCED_CONTEXT_SYMBOLS = 12
    private const val MAX_CONCURRENT_ADVANCED_CONTEXT = 4
    private const val MAX_ONE_MINUTE_ANALYSIS_SYMBOLS = 100
    private const val MAX_CONCURRENT_ONE_MINUTE_ANALYSIS = 6
    private data class SymbolScanOutcome(
        val signal: Signal?,
        val analysed: Boolean,
        val rejection: String? = null,
        val candles: List<OhlcCandle>? = null
    )
    private data class OpenInterestObservation(val value: Double, val timestampMs: Long)
    private data class AdvancedMarketSnapshot(
        val fifteenMinuteBars: List<OhlcCandle>,
        val oneHourBars: List<OhlcCandle>,
        val openInterestChangePct: Double?,
        val orderBook: OrderBookNotional?,
        val orderFlow: OrderFlowMetrics?,
        val positioningSnapshot: FuturesPositioningSnapshot?,
        val ethBaseTimeframeBars: List<OhlcCandle>
    )
    private val openInterestSnapshots = ConcurrentHashMap<String, OpenInterestObservation>()
    private val ethBaseBarsCache = ConcurrentHashMap<Int, Pair<Long, List<OhlcCandle>>>()
    private const val MAX_ORDER_FLOW_SYMBOLS = 12
    private val orderFlowEngines = ConcurrentHashMap<String, OrderFlowIntelligence>()
    private val orderFlowSnapshotInFlight = ConcurrentHashMap.newKeySet<String>()
    private val orderFlowSnapshotRetryAfterMs = ConcurrentHashMap<String, Long>()
    private val orderFlowScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    @Volatile private var orderFlowSocket: WebSocket? = null
    @Volatile private var orderFlowLiquidationSocket: WebSocket? = null
    @Volatile private var orderFlowSubscribedSymbols: Set<String> = emptySet()
    @Volatile private var orderFlowRecorder: OrderFlowRecorder? = null
    @Volatile private var orderFlowRecorderJob: kotlinx.coroutines.Job? = null

    // Reuse HTTP connections instead of negotiating a new connection for each candle request.
    private val restClient = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(8, TimeUnit.SECONDS)
        .callTimeout(10, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()

    private fun get(path: String): String {
        val request = Request.Builder()
            .url("https://fapi.binance.com$path")
            .header("User-Agent", "SPLED-TRADING-Paper/2.0")
            .get()
            .build()
        restClient.newCall(request).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (response.code == 418 || response.code == 429) {
                throw BinanceRateLimitException(response.code, body.take(120))
            }
            if (!response.isSuccessful) {
                throw IllegalStateException("Binance HTTP ${response.code}: ${body.take(120)}")
            }
            return body
        }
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

    /** Returns only a synchronized, fresh local USD-M book plus recent trade-flow metrics. */
    fun orderFlowMetrics(symbol: String): OrderFlowMetrics? =
        orderFlowEngines[symbol]?.metrics(BinanceServerClock.nowMs())

    fun orderFlowLastEventAtMs(symbol: String): Long =
        orderFlowEngines[symbol]?.lastEventAtMs() ?: 0L

    /**
     * Maintains a separate high-frequency public socket because Binance routes diff-depth
     * streams through /public, not the /market route used by ticker and mark-price streams.
     */
    @Synchronized
    fun ensureOrderFlowStream(
        symbols: List<String>,
        context: Context? = null,
        onState: (String) -> Unit = {}
    ) {
        val eligible = symbols.distinct()
            .filter { it.matches(Regex("^[A-Z0-9_]{3,30}$")) }
            .take(MAX_ORDER_FLOW_SYMBOLS)
        if (eligible.isEmpty()) {
            orderFlowSocket?.cancel()
            orderFlowSocket = null
            orderFlowLiquidationSocket?.cancel()
            orderFlowLiquidationSocket = null
            orderFlowSubscribedSymbols = emptySet()
            orderFlowEngines.clear()
            orderFlowSnapshotRetryAfterMs.clear()
            return
        }
        context?.applicationContext?.let { startOrderFlowRecorder(it) }
        val now = BinanceServerClock.nowMs().takeIf { it > 0L } ?: System.currentTimeMillis()
        val sameSymbols = eligible.toSet() == orderFlowSubscribedSymbols
        val allFresh = eligible.all { symbol ->
            val last = orderFlowLastEventAtMs(symbol)
            last > 0L && now - last in 0L..15_000L
        }
        if (sameSymbols && orderFlowSocket != null && orderFlowLiquidationSocket != null && allFresh) return

        orderFlowSocket?.cancel()
        orderFlowSocket = null
        orderFlowLiquidationSocket?.cancel()
        orderFlowLiquidationSocket = null
        orderFlowEngines.keys.toList().filterNot { it in eligible }.forEach { orderFlowEngines.remove(it) }
        orderFlowSnapshotRetryAfterMs.keys.toList().filterNot { it in eligible }.forEach { orderFlowSnapshotRetryAfterMs.remove(it) }
        orderFlowSubscribedSymbols = eligible.toSet()
        val streams = eligible.flatMap { symbol ->
            val key = symbol.lowercase(Locale.US)
            listOf("$key@aggTrade", "$key@depth@100ms")
        }.joinToString("/")
        val request = Request.Builder()
            .url("wss://fstream.binance.com/public/stream?streams=$streams")
            .build()
        val socket = wsClient.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                onState("USDⓈ-M order-flow stream connected · ${eligible.size} symbols")
                eligible.forEach { symbol ->
                    refreshOrderFlowSnapshot(symbol, orderFlowEngines.getOrPut(symbol) { OrderFlowIntelligence() }, onState)
                }
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                try {
                    val root = JSONObject(text)
                    val data = root.optJSONObject("data") ?: root
                    val symbol = data.optString("s")
                    if (symbol !in eligible) return
                    val engine = orderFlowEngines.getOrPut(symbol) { OrderFlowIntelligence() }
                    when (data.optString("e")) {
                        "aggTrade" -> {
                            val price = data.optString("p").toDoubleOrNull() ?: return
                            val quantity = data.optString("q").toDoubleOrNull() ?: return
                            val timestamp = data.optLong("T", 0L)
                            engine.onAggressorTrade(OrderFlowAggressorTrade(
                                price = price,
                                quantity = quantity,
                                buyerIsMaker = data.optBoolean("m", false),
                                eventTimeMs = timestamp
                            ))
                        }
                        "depthUpdate" -> {
                            val update = OrderFlowDepthUpdate(
                                firstUpdateId = data.optLong("U", 0L),
                                finalUpdateId = data.optLong("u", 0L),
                                previousFinalUpdateId = data.optLong("pu", 0L),
                                bids = parseOrderFlowLevels(data.optJSONArray("b")),
                                asks = parseOrderFlowLevels(data.optJSONArray("a")),
                                eventTimeMs = data.optLong("E", 0L)
                            )
                            if (engine.onDepthUpdate(update)) {
                                refreshOrderFlowSnapshot(symbol, engine, onState)
                            }
                        }
                    }
                } catch (_: Exception) {
                    // A malformed/partial stream message is ignored; the book sequence guard
                    // will request a fresh snapshot if the next valid update reveals a gap.
                }
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                onState("Order-flow stream reconnecting")
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                if (orderFlowSocket === webSocket) orderFlowSocket = null
                onState("Order-flow stream closed · $code")
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                if (orderFlowSocket === webSocket) orderFlowSocket = null
                onState("Order-flow stream error · ${t.message?.take(70) ?: "connection failed"}")
            }
        })
        orderFlowSocket = socket
        ensureOrderFlowLiquidationStream(onState)
    }

    private fun ensureOrderFlowLiquidationStream(onState: (String) -> Unit) {
        if (orderFlowLiquidationSocket != null) return
        val request = Request.Builder()
            .url("wss://fstream.binance.com/market/stream?streams=!forceOrder@arr")
            .build()
        val socket = wsClient.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                onState("USDⓈ-M liquidation snapshot stream connected")
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                try {
                    val root = JSONObject(text)
                    val data = root.optJSONObject("data") ?: root
                    if (data.optString("e") != "forceOrder") return
                    if (data.has("st") && data.optInt("st") != 1) return
                    val order = data.optJSONObject("o") ?: return
                    val symbol = order.optString("s")
                    if (symbol !in orderFlowSubscribedSymbols) return
                    val price = order.optString("ap").toDoubleOrNull()
                        ?: order.optString("p").toDoubleOrNull() ?: return
                    // Use last-fill quantity; cumulative filled quantity would double count snapshots.
                    val lastFill = order.optString("l").toDoubleOrNull() ?: return
                    val eventTime = order.optLong("T", data.optLong("E", 0L))
                    orderFlowEngines[symbol]?.onLiquidation(
                        orderSide = order.optString("S"),
                        averagePrice = price,
                        lastFillQuantity = lastFill,
                        eventTimeMs = eventTime
                    )
                } catch (_: Exception) {
                    // Ignore malformed snapshots; they never alter the local depth book.
                }
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                onState("Liquidation stream reconnecting")
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                if (orderFlowLiquidationSocket === webSocket) orderFlowLiquidationSocket = null
                onState("Liquidation stream closed · $code")
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                if (orderFlowLiquidationSocket === webSocket) orderFlowLiquidationSocket = null
                onState("Liquidation stream error · ${t.message?.take(60) ?: "connection failed"}")
            }
        })
        orderFlowLiquidationSocket = socket
    }

    private fun startOrderFlowRecorder(context: Context) {
        if (orderFlowRecorderJob?.isActive == true) return
        orderFlowRecorder = OrderFlowRecorder(File(context.filesDir, "order-flow"))
        orderFlowRecorderJob = orderFlowScope.launch {
            while (kotlinx.coroutines.currentCoroutineContext().isActive) {
                val recorder = orderFlowRecorder ?: break
                val symbols = orderFlowSubscribedSymbols.toList()
                symbols.forEach { symbol ->
                    val metrics = orderFlowMetrics(symbol)
                    if (metrics != null) recorder.append(symbol, metrics)
                }
                delay(1_000L)
            }
        }
    }

    private fun parseOrderFlowLevels(rows: JSONArray?): List<OrderFlowLevel> {
        if (rows == null) return emptyList()
        return buildList {
            for (i in 0 until rows.length()) {
                val level = rows.optJSONArray(i) ?: continue
                val price = level.optString(0).toDoubleOrNull() ?: continue
                val quantity = level.optString(1).toDoubleOrNull() ?: continue
                if (price.isFinite() && price > 0.0 && quantity.isFinite() && quantity >= 0.0) {
                    add(OrderFlowLevel(price, quantity))
                }
            }
        }
    }

    private fun refreshOrderFlowSnapshot(
        symbol: String,
        engine: OrderFlowIntelligence,
        onState: (String) -> Unit
    ) {
        val wallNow = System.currentTimeMillis()
        if (wallNow < (orderFlowSnapshotRetryAfterMs[symbol] ?: 0L)) return
        if (!orderFlowSnapshotInFlight.add(symbol)) return
        orderFlowScope.launch {
            try {
                val body = JSONObject(get("/fapi/v1/depth?symbol=$symbol&limit=100"))
                val snapshot = OrderFlowDepthSnapshot(
                    lastUpdateId = body.optLong("lastUpdateId", 0L),
                    bids = parseOrderFlowLevels(body.optJSONArray("bids")),
                    asks = parseOrderFlowLevels(body.optJSONArray("asks")),
                    receivedAtMs = BinanceServerClock.nowMs().takeIf { it > 0L } ?: System.currentTimeMillis()
                )
                val ready = engine.installSnapshot(snapshot)
                orderFlowSnapshotRetryAfterMs.remove(symbol)
                onState(if (ready) {
                    "Order-flow local book synchronized · $symbol"
                } else if (engine.needsSnapshot()) {
                    "Order-flow sequence gap · resynchronizing $symbol"
                } else {
                    "Order-flow snapshot received · waiting for depth bridge · $symbol"
                })
                if (engine.needsSnapshot()) {
                    orderFlowSnapshotRetryAfterMs[symbol] = System.currentTimeMillis() + 2_000L
                }
            } catch (e: BinanceRateLimitException) {
                orderFlowSnapshotRetryAfterMs[symbol] = System.currentTimeMillis() + 30_000L
                onState("Order-flow snapshot rate limited · $symbol")
            } catch (e: Exception) {
                orderFlowSnapshotRetryAfterMs[symbol] = System.currentTimeMillis() + 5_000L
                onState("Order-flow snapshot unavailable · $symbol")
            } finally {
                orderFlowSnapshotInFlight.remove(symbol)
            }
        }
    }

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
        // Binance's all-market feed is a 1-second largest-order snapshot per symbol, not a complete tape.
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
                    val event = data.optString("e")
                    val symbol = data.optString("s")
                    if (symbol.isBlank()) return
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

    /** Exact fundingTime, fundingRate and settlement markPrice from Binance history. */
    fun fetchFundingSettlements(symbol: String, startTimeMs: Long, endTimeMs: Long): List<FundingSettlement> {
        require(symbol.matches(Regex("^[A-Z0-9_]+$"))) { "Invalid symbol" }
        require(startTimeMs > 0L && endTimeMs >= startTimeMs) { "Invalid funding history window" }
        val records = mutableListOf<FundingSettlement>()
        var cursor = startTimeMs
        var pages = 0
        while (cursor <= endTimeMs && pages < 100) {
            val rows = JSONArray(get("/fapi/v1/fundingRate?symbol=" + symbol + "&startTime=" + cursor + "&endTime=" + endTimeMs + "&limit=1000"))
            if (rows.length() == 0) break
            val batch = (0 until rows.length()).mapNotNull { index ->
                val row = rows.getJSONObject(index)
                val rate = row.optString("fundingRate").toDoubleOrNull() ?: return@mapNotNull null
                val mark = row.optString("markPrice").toDoubleOrNull() ?: return@mapNotNull null
                val time = row.optLong("fundingTime", 0L)
                if (time <= 0L || mark <= 0.0 || !rate.isFinite()) null
                else FundingSettlement(row.optString("symbol"), time, rate, mark)
            }.sortedBy { it.fundingTimeMs }
            if (batch.isEmpty()) break
            records.addAll(batch)
            val lastTime = batch.last().fundingTimeMs
            if (lastTime < cursor) throw IllegalStateException("Funding history pagination did not advance")
            if (rows.length() < 1000) break
            cursor = lastTime + 1L
            pages++
        }
        if (pages >= 100 && cursor <= endTimeMs) throw IllegalStateException("Funding history catch-up exceeded page limit")
        return records.distinctBy { it.fundingTimeMs }.sortedBy { it.fundingTimeMs }
    }

    suspend fun fetchCandles(symbol: String, interval: String): List<OhlcCandle> = withContext(Dispatchers.IO) {
        val raw = JSONArray(get("/fapi/v1/klines?symbol=$symbol&interval=$interval&limit=72"))
        (0 until raw.length()).map { i ->
            val k = raw.getJSONArray(i)
            OhlcCandle(
                k.getString(1).toDouble(), k.getString(2).toDouble(),
                k.getString(3).toDouble(), k.getString(4).toDouble(), k.getString(5).toDouble(),
                k.optDouble(9, Double.NaN).takeIf { it.isFinite() }
            )
        }
    }

    private fun <T> optionalMarketData(block: () -> T): T? {
        return try {
            block()
        } catch (e: BinanceRateLimitException) {
            throw e
        } catch (_: Exception) {
            null
        }
    }

    private fun cachedEthBaseBars(timeframeMinutes: Int): List<OhlcCandle> {
        val interval = if (timeframeMinutes == 1) 1 else 5
        val now = System.currentTimeMillis()
        val cached = ethBaseBarsCache[interval]
        if (cached != null && now - cached.first in 0L..45_000L) return cached.second
        val fresh = optionalMarketData {
            parseCandles(closedCandles(JSONArray(
                get("/fapi/v1/klines?symbol=ETHUSDT&interval=${interval}m&limit=80")
            )))
        }.orEmpty()
        if (fresh.isNotEmpty()) ethBaseBarsCache[interval] = now to fresh
        return fresh.ifEmpty { cached?.second.orEmpty() }
    }

    private fun fetchAdvancedMarketSnapshot(symbol: String, baseTimeframeMinutes: Int): AdvancedMarketSnapshot {
        val fifteenMinuteBars = optionalMarketData {
            parseCandles(closedCandles(JSONArray(
                get("/fapi/v1/klines?symbol=$symbol&interval=15m&limit=80")
            )))
        }.orEmpty()
        val oneHourBars = optionalMarketData {
            parseCandles(closedCandles(JSONArray(
                get("/fapi/v1/klines?symbol=$symbol&interval=1h&limit=80")
            )))
        }.orEmpty()

        val now = System.currentTimeMillis()
        val currentOpenInterest = optionalMarketData {
            JSONObject(get("/fapi/v1/openInterest?symbol=$symbol"))
                .optString("openInterest").toDoubleOrNull()
                ?.takeIf { it.isFinite() && it > 0.0 }
                ?: throw IllegalStateException("Invalid open interest")
        }
        var openInterestChangePct: Double? = null
        if (currentOpenInterest != null) {
            val previous = openInterestSnapshots[symbol]
            if (previous != null) {
                val age = now - previous.timestampMs
                if (age in 30_000L..600_000L) {
                    openInterestChangePct = FuturesContractPolicy.openInterestChangePct(
                        previous.value, currentOpenInterest
                    )
                }
                if (age >= 30_000L) {
                    openInterestSnapshots[symbol] = OpenInterestObservation(currentOpenInterest, now)
                }
            } else {
                openInterestSnapshots[symbol] = OpenInterestObservation(currentOpenInterest, now)
            }
        }

        val orderBook = optionalMarketData {
            val depth = JSONObject(get("/fapi/v1/depth?symbol=$symbol&limit=20"))
            fun notionalFor(side: String): Double {
                val levels = depth.optJSONArray(side) ?: return 0.0
                var total = 0.0
                for (i in 0 until levels.length()) {
                    val level = levels.optJSONArray(i) ?: continue
                    val price = level.optString(0).toDoubleOrNull() ?: continue
                    val quantity = level.optString(1).toDoubleOrNull() ?: continue
                    if (price.isFinite() && quantity.isFinite() && price > 0.0 && quantity > 0.0) {
                        total += price * quantity
                    }
                }
                return total
            }
            OrderBookNotional(notionalFor("bids"), notionalFor("asks"))
        }
        val globalLongShortRow = optionalMarketData {
            JSONArray(get("/futures/data/globalLongShortAccountRatio?symbol=$symbol&period=5m&limit=1")).optJSONObject(0)
        }
        val takerRatioRow = optionalMarketData {
            JSONArray(get("/futures/data/takerlongshortRatio?symbol=$symbol&period=5m&limit=1")).optJSONObject(0)
        }
        val premiumRow = optionalMarketData { JSONObject(get("/fapi/v1/premiumIndex?symbol=$symbol")) }
        val ratioTime = globalLongShortRow?.optLong("timestamp", 0L)?.takeIf { it > 0L }
        val takerTime = takerRatioRow?.optLong("timestamp", 0L)?.takeIf { it > 0L }
        val exchangeObservedAt = BinanceServerClock.nowMs().takeIf { it > 0L }
        val positioningObservedAt = listOfNotNull(
            ratioTime, takerTime, exchangeObservedAt.takeIf { openInterestChangePct != null || premiumRow != null }
        ).minOrNull() ?: 0L
        val mark = premiumRow?.optString("markPrice")?.toDoubleOrNull()
        val index = premiumRow?.optString("indexPrice")?.toDoubleOrNull()
        val positioningSnapshot = FuturesPositioningSnapshot(
            symbol = symbol,
            observedAtMs = positioningObservedAt,
            openInterestChangePct = openInterestChangePct,
            globalLongShortAccountRatio = globalLongShortRow?.optString("longShortRatio")?.toDoubleOrNull(),
            takerBuySellRatio = takerRatioRow?.optString("buySellRatio")?.toDoubleOrNull(),
            fundingRatePct = premiumRow?.optString("lastFundingRate")?.toDoubleOrNull()?.times(100.0),
            markIndexPremiumPct = if (mark != null && index != null && index > 0.0) (mark / index - 1.0) * 100.0 else null
        )
        return AdvancedMarketSnapshot(
            fifteenMinuteBars = fifteenMinuteBars,
            oneHourBars = oneHourBars,
            openInterestChangePct = openInterestChangePct,
            orderBook = orderBook,
            orderFlow = orderFlowMetrics(symbol),
            positioningSnapshot = positioningSnapshot,
            ethBaseTimeframeBars = cachedEthBaseBars(baseTimeframeMinutes)
        )
    }

    suspend fun scan(
        context: Context? = null,
        onUniverseReady: (Map<String, Double>) -> Unit = {},
        onProgress: (completed: Int, total: Int) -> Unit = { _, _ -> }
    ): ScanResult = withContext(Dispatchers.IO) {
        if (!scanMutex.tryLock()) throw ScanAlreadyRunningException()
        try {
        val clockRequestStartedAt = System.currentTimeMillis()
        val clockPayload = JSONObject(get("/fapi/v1/time"))
        val clockResponseReceivedAt = System.currentTimeMillis()
        if (!BinanceServerClock.synchronize(
                clockPayload.optLong("serverTime", 0L),
                clockRequestStartedAt,
                clockResponseReceivedAt
            )
        ) {
            throw IllegalStateException("Binance server clock sample is invalid or too slow; scan skipped")
        }
        val info = JSONObject(get("/fapi/v1/exchangeInfo")).getJSONArray("symbols")
        val tickers = JSONArray(get("/fapi/v1/ticker/24hr"))
        val books = JSONArray(get("/fapi/v1/ticker/bookTicker"))
        val allowed = HashSet<String>()
        val tickSizes = HashMap<String, Double>()
        for (i in 0 until info.length()) {
            val s = info.getJSONObject(i)
            val symbol = s.optString("symbol")
            if (FuturesContractPolicy.isEligibleUsdtPerpetual(
                    symbol, s.optString("baseAsset"), s.optString("quoteAsset"),
                    s.optString("marginAsset"), s.optString("contractType"), s.optString("status")
                )
            ) {
                allowed.add(symbol)
                val filters = s.optJSONArray("filters")
                if (filters != null) for (j in 0 until filters.length()) {
                    val filter = filters.optJSONObject(j) ?: continue
                    if (filter.optString("filterType") == "PRICE_FILTER") {
                        val tick = filter.optString("tickSize").toDoubleOrNull()
                        if (tick != null && tick.isFinite() && tick > 0.0) tickSizes[symbol] = tick
                    }
                }
            }
        }

        val bookQuotes = mutableMapOf<String, BestBidAskQuote>()
        for (i in 0 until books.length()) {
            val row = books.optJSONObject(i) ?: continue
            val symbol = row.optString("symbol")
            val bid = row.optString("bidPrice").toDoubleOrNull() ?: continue
            val ask = row.optString("askPrice").toDoubleOrNull() ?: continue
            val quote = BestBidAskQuote(
                bidPrice = bid,
                askPrice = ask,
                updatedAtMs = row.optLong("time", System.currentTimeMillis())
            )
            if (symbol.isNotBlank() && quote.spreadPct() != null) {
                bookQuotes[symbol] = quote
            }
        }

        val eligibleTickers = (0 until tickers.length()).map { tickers.getJSONObject(it) }
            .filter {
                it.optString("symbol") in allowed &&
                    it.optDouble("quoteVolume").isFinite() &&
                    it.optDouble("quoteVolume") >= 1_000_000.0
            }
        val maximumUniverseTurnover = eligibleTickers.maxOfOrNull {
            it.optDouble("quoteVolume")
        }?.coerceAtLeast(1.0) ?: 1.0
        val ranked = eligibleTickers
            .sortedByDescending { row ->
                val symbol = row.optString("symbol")
                val lastPrice = row.optDouble("lastPrice")
                val dailyMove = row.optDouble("priceChangePercent")
                val dailyRange = if (lastPrice.isFinite() && lastPrice > 0.0) {
                    ((row.optDouble("highPrice") - row.optDouble("lowPrice")) / lastPrice * 100.0)
                        .coerceAtLeast(0.0)
                } else 0.0
                ContractUniverseRankingPolicy.score(
                    quoteVolume = row.optDouble("quoteVolume"),
                    maxQuoteVolume = maximumUniverseTurnover,
                    dailyRangePct = dailyRange,
                    dailyMovePct = dailyMove,
                    spreadPct = bookQuotes[symbol]?.spreadPct()
                )
            }
            .take(500)

        // BTC is both a soft market-regime input and the relative-strength benchmark.
        val btcCandles = runCatching {
            parseCandles(closedCandles(JSONArray(
                get("/fapi/v1/klines?symbol=BTCUSDT&interval=${ShortTermMovementIntelligence.INPUT_INTERVAL}&limit=80")
            )))
        }.getOrDefault(emptyList())
        val btcCloses = btcCandles.map { it.close }
        val btcRegime = if (btcCloses.size < 30) "UNKNOWN" else when {
            ema(btcCloses, 8) > ema(btcCloses, 21) * 1.0002 -> "BULL"
            ema(btcCloses, 8) < ema(btcCloses, 21) * 0.9998 -> "BEAR"
            else -> "SIDEWAYS"
        }
        val signals = mutableListOf<Signal>()
        val rejectionReasons = mutableMapOf<String, Int>()
        val prices = mutableMapOf<String, Double>()
        ranked.forEach { row ->
            val px = row.optDouble("lastPrice", Double.NaN)
            if (px.isFinite() && px > 0.0) prices[row.optString("symbol")] = px
        }
        onUniverseReady(prices.toMap())
        val baseScanTotal = minOf(ranked.size, MAX_DEEP_ANALYSIS_SYMBOLS)
        val oneMinuteScanTotal = minOf(ranked.size, MAX_ONE_MINUTE_ANALYSIS_SYMBOLS)
        val scanTotal = baseScanTotal + oneMinuteScanTotal
        onProgress(0, scanTotal)
        val rateLimited = AtomicBoolean(false)
        val scanProgressCount = AtomicInteger(0)
        val oneMinuteTickers = ranked.take(MAX_ONE_MINUTE_ANALYSIS_SYMBOLS)
        // Start 1m analysis as soon as each top-ranked symbol's 5m context is ready.
        // It must not wait for all 500 slower 5m requests to finish.
        val fiveMinuteReady = oneMinuteTickers.associate { ticker ->
            ticker.optString("symbol") to CompletableDeferred<List<OhlcCandle>?>()
        }
        val outcomesDeferred = async {
            coroutineScope {
                val gate = Semaphore(permits = MAX_CONCURRENT_SYMBOL_ANALYSIS)
                ranked.take(MAX_DEEP_ANALYSIS_SYMBOLS).map { ticker ->
                    async {
                        val symbol = ticker.optString("symbol")
                        val ready = fiveMinuteReady[symbol]
                        val outcome = gate.withPermit {
                            if (rateLimited.get()) {
                                ready?.complete(null)
                                return@withPermit SymbolScanOutcome(null, false, "Binance rate limit · scan paused")
                            }
                            try {
                                val bars = closedCandles(JSONArray(
                                    get("/fapi/v1/klines?symbol=$symbol&interval=${ShortTermMovementIntelligence.INPUT_INTERVAL}&limit=99")
                                ))
                                val candles = parseCandles(bars)
                                ready?.complete(candles)
                                val analysed = bars.length() >= 30
                                val spread = bookQuotes[symbol]?.spreadPct() ?: Double.NaN
                                var planRejection: String? = null
                                val signal = buildShortTermSignal(symbol, bars, spread, 5) {
                                    planRejection = it
                                }
                                SymbolScanOutcome(
                                    signal = signal,
                                    analysed = analysed,
                                    rejection = if (signal == null) "5m · ${planRejection ?: "signal plan unavailable"}" else null,
                                    candles = candles
                                )
                            } catch (e: BinanceRateLimitException) {
                                ready?.complete(null)
                                rateLimited.set(true)
                                SymbolScanOutcome(null, false, "Binance rate limit · scan paused")
                            } catch (e: kotlinx.coroutines.CancellationException) {
                                ready?.complete(null)
                                throw e
                            } catch (e: Exception) {
                                ready?.complete(null)
                                SymbolScanOutcome(null, false, "Market data unavailable · ${e.javaClass.simpleName}")
                            }
                        }
                        onProgress(scanProgressCount.incrementAndGet(), scanTotal)
                        outcome
                    }
                }.awaitAll()
            }
        }
        val oneMinuteOutcomesDeferred = async {
            coroutineScope {
                val gate = Semaphore(permits = MAX_CONCURRENT_ONE_MINUTE_ANALYSIS)
                oneMinuteTickers.map { ticker ->
                    async {
                        val symbol = ticker.optString("symbol")
                        val outcome = gate.withPermit {
                            if (rateLimited.get()) {
                                return@withPermit SymbolScanOutcome(null, false, "Binance rate limit · 1m quick scan paused")
                            }
                            val fiveMinuteBars = fiveMinuteReady[symbol]?.await().orEmpty()
                            if (fiveMinuteBars.size < 25) {
                                return@withPermit SymbolScanOutcome(null, false, "5m direction context unavailable")
                            }
                            try {
                                val oneMinuteBars = closedCandles(JSONArray(
                                    get("/fapi/v1/klines?symbol=$symbol&interval=1m&limit=99")
                                ))
                                val spread = bookQuotes[symbol]?.spreadPct() ?: Double.NaN
                                var planRejection: String? = null
                                val fastSignal = buildShortTermSignal(symbol, oneMinuteBars, spread, 1) {
                                    planRejection = it
                                }
                                val aligned = fastSignal?.takeIf {
                                    OpportunityRankingPolicy.isFiveMinuteTrendAligned(fiveMinuteBars, it.side)
                                }
                                SymbolScanOutcome(
                                    signal = aligned,
                                    analysed = oneMinuteBars.length() >= 30,
                                    rejection = when {
                                        fastSignal == null -> "1m · ${planRejection ?: "signal plan unavailable"}"
                                        aligned == null -> "1m trigger opposed to completed 5m trend"
                                        else -> null
                                    },
                                    candles = parseCandles(oneMinuteBars)
                                )
                            } catch (e: BinanceRateLimitException) {
                                rateLimited.set(true)
                                SymbolScanOutcome(null, false, "Binance rate limit · 1m quick scan paused")
                            } catch (e: kotlinx.coroutines.CancellationException) {
                                throw e
                            } catch (e: Exception) {
                                SymbolScanOutcome(null, false, "1m market data unavailable · ${e.javaClass.simpleName}")
                            }
                        }
                        onProgress(scanProgressCount.incrementAndGet(), scanTotal)
                        outcome
                    }
                }.awaitAll()
            }
        }
        val outcomes = outcomesDeferred.await()
        val oneMinuteOutcomes = oneMinuteOutcomesDeferred.await()

        // Keep the 5m background trend for later structure/context calculations.

        val fiveMinutePlans = outcomes.count { it.signal != null }
        val oneMinutePlans = oneMinuteOutcomes.count { it.signal != null }
        val analysedCount = outcomes.count { it.analysed } + oneMinuteOutcomes.count { it.analysed }
        // Preserve the exact candle interval that generated each candidate. The 1m
        // candidate must never receive 5m structure/CVD/relative-strength calculations.
        val candlesBySymbolAndTimeframe = mutableMapOf<Pair<String, Int>, List<OhlcCandle>>()
        ranked.take(MAX_DEEP_ANALYSIS_SYMBOLS).zip(outcomes).forEach { (ticker, outcome) ->
            outcome.candles?.let { candlesBySymbolAndTimeframe[ticker.optString("symbol") to 5] = it }
        }
        ranked.take(MAX_ONE_MINUTE_ANALYSIS_SYMBOLS).zip(oneMinuteOutcomes).forEach { (ticker, outcome) ->
            outcome.candles?.let { candlesBySymbolAndTimeframe[ticker.optString("symbol") to 1] = it }
        }
        val btcOneMinuteCandles = if (oneMinuteOutcomes.any { it.signal != null }) {
            runCatching {
                parseCandles(closedCandles(JSONArray(
                    get("/fapi/v1/klines?symbol=BTCUSDT&interval=1m&limit=99")
                )))
            }.getOrDefault(emptyList())
        } else emptyList()

        fun addRegimeAdjustedSignal(signal: Signal) {
            val btcHeadwind = (btcRegime == "BULL" && signal.side == "SHORT") ||
                (btcRegime == "BEAR" && signal.side == "LONG")
            val btcTailwind = (btcRegime == "BULL" && signal.side == "LONG") ||
                (btcRegime == "BEAR" && signal.side == "SHORT")
            val adjustedScore = (signal.score + (if (btcTailwind) 2.0 else 0.0) -
                (if (btcHeadwind) 3.0 else 0.0)).coerceIn(0.0, 98.0)
            val preliminaryNetRisk = signal.targetNetPct / (signal.stopPct + (NetProfitPolicy.estimatedRoundTripCostPct(signal.spreadPct) ?: NetProfitPolicy.ROUND_TRIP_FEE_PCT)).coerceAtLeast(0.05)
            signals.add(signal.copy(
                score = adjustedScore,
                rankingScore = OpportunityRankingPolicy.rankScore(
                    adjustedScore, preliminaryNetRisk, signal.targetNetPct,
                    signal.spreadPct, signal.estimatedMinutesToTarget
                ),
                reason = signal.reason + " · BTC 5m $btcRegime" +
                    if (btcHeadwind) " (counter-trend)" else ""
            ))
        }
        for (outcome in outcomes + oneMinuteOutcomes) {
            outcome.rejection?.let { reason ->
                rejectionReasons[reason] = (rejectionReasons[reason] ?: 0) + 1
            }
            outcome.signal?.let(::addRegimeAdjustedSignal)
        }

        // Add independent higher-timeframe / structure / flow / OI / depth context to a
        // bounded shortlist. Base structure/CVD/relative strength now use the candidate's
        // own source timeframe; unavailable auxiliary data stays neutral.
        val preliminaryCandidates = signals
            .groupBy { it.symbol }
            .values.mapNotNull { sameSymbol -> sameSymbol.maxByOrNull { it.rankingScore } }
            .sortedByDescending { it.rankingScore }
        val contextCandidates = preliminaryCandidates.take(MAX_ADVANCED_CONTEXT_SYMBOLS)
        // The first scan starts capture; subsequent scans consume only synchronized rolling data.
        // The stream remains process-scoped so it also serves manual scans between paper cycles.
        ensureOrderFlowStream(
            contextCandidates.map { it.symbol },
            context = context,
            onState = { message ->
                context?.getSharedPreferences("spled_bg_status", Context.MODE_PRIVATE)?.edit()
                    ?.putString("order_flow_state", message)
                    ?.putLong("order_flow_state_updated", System.currentTimeMillis())
                    ?.apply()
            }
        )
        val contextSignals = coroutineScope {
            val gate = Semaphore(permits = MAX_CONCURRENT_ADVANCED_CONTEXT)
            contextCandidates.map { signal ->
                async(Dispatchers.IO) {
                    gate.withPermit {
                        if (rateLimited.get()) return@withPermit signal
                        val sourceBars = candlesBySymbolAndTimeframe[
                            signal.symbol to signal.timeframeMinutes
                        ].orEmpty()
                        if (sourceBars.size < 30) return@withPermit signal
                        val matchingBtcBars = if (signal.timeframeMinutes == 1)
                            btcOneMinuteCandles else btcCandles
                        try {
                            val snapshot = fetchAdvancedMarketSnapshot(signal.symbol, signal.timeframeMinutes)
                            val context = AdvancedMarketIntelligence.evaluate(
                                side = signal.side,
                                baseTimeframeBars = sourceBars,
                                fifteenMinuteBars = snapshot.fifteenMinuteBars,
                                oneHourBars = snapshot.oneHourBars,
                                btcBaseTimeframeBars = matchingBtcBars,
                                baseTimeframeMinutes = signal.timeframeMinutes,
                                btcBaseTimeframeMinutes = signal.timeframeMinutes,
                                openInterestChangePct = snapshot.openInterestChangePct,
                                orderBook = snapshot.orderBook,
                                orderFlow = snapshot.orderFlow,
                                positioningSnapshot = snapshot.positioningSnapshot,
                                ethBaseTimeframeBars = snapshot.ethBaseTimeframeBars
                            )
                            signal.copy(
                                score = (signal.score + context.scoreAdjustment).coerceIn(0.0, 98.0),
                                reason = signal.reason + " · " + context.summary
                            )
                        } catch (e: BinanceRateLimitException) {
                            rateLimited.set(true)
                            signal
                        } catch (e: kotlinx.coroutines.CancellationException) {
                            throw e
                        } catch (_: Exception) {
                            signal
                        }
                    }
                }
            }.awaitAll()
        }
        val enrichedBySymbol = contextCandidates.zip(contextSignals).associate { it.first.symbol to it.second }
        val candidates = preliminaryCandidates.map { signal ->
            val enriched = enrichedBySymbol[signal.symbol] ?: signal
            val preliminaryNetRisk = enriched.targetNetPct / (enriched.stopPct + (NetProfitPolicy.estimatedRoundTripCostPct(enriched.spreadPct) ?: NetProfitPolicy.ROUND_TRIP_FEE_PCT)).coerceAtLeast(0.05)
            enriched.copy(rankingScore = OpportunityRankingPolicy.rankScore(
                enriched.score, preliminaryNetRisk, enriched.targetNetPct,
                enriched.spreadPct, enriched.estimatedMinutesToTarget
            ))
        }.sortedByDescending { it.rankingScore }
        // Verify every preliminary candidate; the old top-20 cap hid lower-ranked valid setups.
        val livePrices = if (candidates.isEmpty()) emptyMap() else
            runCatching { fetchPrices(candidates.map { it.symbol }) }.getOrDefault(emptyMap())
        val allPremiums = runCatching { fetchPremiumIndex() }.getOrDefault(emptyMap())
        // Take the executable quote snapshot last so it stays fresh through all candidate checks.
        val quoteSnapshotTime = System.currentTimeMillis()
        val freshBookQuotes = runCatching {
            val rows = JSONArray(get("/fapi/v1/ticker/bookTicker"))
            buildMap {
                for (i in 0 until rows.length()) {
                    val row = rows.optJSONObject(i) ?: continue
                    val symbol = row.optString("symbol")
                    val bid = row.optString("bidPrice").toDoubleOrNull() ?: continue
                    val ask = row.optString("askPrice").toDoubleOrNull() ?: continue
                    val quote = BestBidAskQuote(bid, ask, quoteSnapshotTime)
                    if (symbol.isNotBlank() && quote.spreadPct() != null) put(symbol, quote)
                }
            }
        }.getOrDefault(emptyMap())
        onProgress(scanTotal, scanTotal)
        val now = System.currentTimeMillis()
        val exchangeNow = BinanceServerClock.nowMs()
        val verified = mutableListOf<Signal>()
        fun recordRejection(reason: String) {
            rejectionReasons[reason] = (rejectionReasons[reason] ?: 0) + 1
        }
        for (signal in candidates) {
            val livePrice = livePrices[signal.symbol]
            val premium = allPremiums[signal.symbol]
            val markPrice = premium?.markPrice ?: livePrice
            val bookQuote = freshBookQuotes[signal.symbol] ?: bookQuotes[signal.symbol]
            val entryQuote = bookQuote?.entryQuotePrice(signal.side)
            val premiumFresh = premium != null && premium.updatedAt > 0L &&
                exchangeNow - premium.updatedAt in 0L..30_000L && premium.nextFundingTimeMs > exchangeNow
            val directionIntact = livePrice != null && markPrice != null && entryQuote != null &&
                WrongWayTradeGuard.liveDirectionIntact(signal.side, signal.entry, livePrice, markPrice, entryQuote)
            val driftLimitPct = SignalFreshnessPolicy.maxEntryDriftPctForTimeframe(
                signal.timeframeMinutes, signal.targetGrossPct
            )
            val signalFresh = SignalFreshnessPolicy.isFreshForTimeframe(
                signal.sourceCandleCloseTimeMs, exchangeNow, signal.timeframeMinutes
            )
            val liveDriftOk = livePrice != null &&
                SignalFreshnessPolicy.isEntryDriftAcceptable(signal.entry, livePrice, driftLimitPct)
            val quoteDriftOk = entryQuote != null &&
                SignalFreshnessPolicy.isEntryDriftAcceptable(signal.entry, entryQuote, driftLimitPct)
            val liveInsideOriginalPlan = livePrice != null &&
                SignalFreshnessPolicy.isPriceInsidePlan(signal.side, livePrice, signal.stop, signal.target)
            val markInsideOriginalPlan = markPrice != null &&
                SignalFreshnessPolicy.isPriceInsidePlan(signal.side, markPrice, signal.stop, signal.target)
            val quoteFresh = bookQuote != null && bookQuote.isFresh(now)
            val basicAccepted = livePrice != null && markPrice != null && premiumFresh &&
                quoteFresh && entryQuote != null && signalFresh && liveDriftOk && quoteDriftOk &&
                liveInsideOriginalPlan && markInsideOriginalPlan && directionIntact
            if (!basicAccepted) {
                val failed = buildList {
                    if (livePrice == null) add("live last price missing")
                    if (markPrice == null) add("mark price missing")
                    if (premium == null) add("Futures mark/funding context missing")
                    else if (!premiumFresh) add("mark/funding context stale")
                    if (!quoteFresh) add("executable bid/ask missing or stale")
                    if (entryQuote == null) add("side-specific entry quote missing")
                    if (!signalFresh) add("signal candle expired")
                    if (!liveDriftOk) add("last-price drift exceeds %.2f%%".format(driftLimitPct))
                    if (!quoteDriftOk) add("entry-quote drift exceeds %.2f%%".format(driftLimitPct))
                    if (!liveInsideOriginalPlan) add("last price outside original stop/target")
                    if (!markInsideOriginalPlan) add("mark price outside original stop/target")
                    if (!directionIntact) add("live direction reversed")
                }
                failed.forEach { reason ->
                    val key = "Live verification · $reason"
                    rejectionReasons[key] = (rejectionReasons[key] ?: 0) + 1
                }
                continue
            }
            if (livePrice == null) { recordRejection("Live execution · last price unavailable after verification"); continue }
            if (markPrice == null) { recordRejection("Live execution · mark price unavailable after verification"); continue }
            if (bookQuote == null) { recordRejection("Live execution · executable book quote missing"); continue }
            val live = livePrice
            val mark = markPrice
            val quote = bookQuote
            val verifiedSpread = quote.spreadPct()
            if (verifiedSpread == null) { recordRejection("Live execution · malformed bid/ask spread"); continue }
            val exitSlipRate = NetProfitPolicy.effectiveSlippageRate(verifiedSpread)
            if (exitSlipRate == null) { recordRejection("Live execution · spread/slippage exceeds configured cap"); continue }
            val tickSize = tickSizes[signal.symbol]
            if (tickSize == null) { recordRejection("Executable plan · exchange tick size missing"); continue }
            val structuralSetup = PriceStructureSetup(
                type = signal.setupType,
                side = signal.side,
                triggerPrice = signal.entry,
                invalidationPrice = signal.stop,
                objectivePrice = signal.target,
                qualityScore = signal.score,
                rationale = signal.reason
            )
            val planDecision = ExecutableTradePlanPolicy.build(structuralSetup, quote, now, tickSize)
            val executablePlan = planDecision.plan
            if (executablePlan == null) {
                recordRejection("Executable plan · ${planDecision.rejectionReason ?: "invalid structure"}")
                continue
            }
            val entryFill = executablePlan.entryFillPrice
            val target = executablePlan.targetPrice
            val finalStop = executablePlan.stopPrice
            if (target <= 0.0) {
                rejectionReasons["Live execution · net target price calculation failed"] =
                    (rejectionReasons["Live execution · net target price calculation failed"] ?: 0) + 1
                continue
            }
            val executableTargetGrossPct = abs(target / entryFill - 1.0) * 100.0
            if (!executableTargetGrossPct.isFinite() ||
                executableTargetGrossPct > signal.targetGrossPct + 0.03
            ) {
                rejectionReasons["Live execution · updated costs exceed planned structural target room"] =
                    (rejectionReasons["Live execution · updated costs exceed planned structural target room"] ?: 0) + 1
                continue
            }
            val actualNetAtTarget = NetProfitPolicy.netReturnPct(
                signal.side, entryFill, target, NetProfitPolicy.FEE_PER_SIDE_RATE, exitSlipRate
            )
            if (actualNetAtTarget == null) {
                recordRejection("Live execution · net return calculation failed")
                continue
            }
            if (actualNetAtTarget + 1e-9 < NetProfitPolicy.ABSOLUTE_MIN_NET_PROFIT_PCT) {
                rejectionReasons["Live execution · net target below 0.40% after current costs"] =
                    (rejectionReasons["Live execution · net target below 0.40% after current costs"] ?: 0) + 1
                continue
            }
            val stopPct = abs(entryFill - finalStop) / entryFill * 100.0
            val stopOnCorrectSide = if (signal.side == "LONG") finalStop < entryFill else finalStop > entryFill
            val stopExitFill = if (signal.side == "LONG") finalStop * (1.0 - exitSlipRate)
                else finalStop * (1.0 + exitSlipRate)
            val grossStopLossPct = if (signal.side == "LONG") (entryFill - stopExitFill) / entryFill * 100.0
                else (stopExitFill - entryFill) / entryFill * 100.0
            val stopFeePct = (NetProfitPolicy.FEE_PER_SIDE_RATE +
                (stopExitFill / entryFill) * NetProfitPolicy.FEE_PER_SIDE_RATE) * 100.0
            val netStopRiskPct = grossStopLossPct + stopFeePct
            val netRewardRisk = actualNetAtTarget / netStopRiskPct
            val finalPriceInsidePlan =
                SignalFreshnessPolicy.isPriceInsidePlan(signal.side, live, finalStop, target) &&
                    SignalFreshnessPolicy.isPriceInsidePlan(signal.side, mark, finalStop, target)
            val riskFailures = buildList {
                if (!stopOnCorrectSide) add("structural stop on wrong side of entry")
                if (!stopPct.isFinite() || stopPct !in 0.05..0.80) add("structural stop distance outside 0.05–0.80%")
                if (!netStopRiskPct.isFinite() || netStopRiskPct <= 0.0 || netStopRiskPct > 1.00) add("net stop risk outside 0–1.00%")
                if (!netRewardRisk.isFinite() || netRewardRisk < 1.30) add("net reward/risk below 1.30")
                if (!finalPriceInsidePlan) add("last or mark price outside final structural plan")
            }
            if (riskFailures.isNotEmpty()) {
                riskFailures.forEach { recordRejection("Live risk · $it") }
                continue
            }
            val rankingScore = OpportunityRankingPolicy.rankScore(
                signal.score, netRewardRisk, actualNetAtTarget,
                verifiedSpread, signal.estimatedMinutesToTarget
            )
            verified.add(signal.copy(
                entry = entryFill,
                stop = finalStop,
                target = target,
                targetGrossPct = executableTargetGrossPct,
                targetNetPct = actualNetAtTarget,
                stopPct = stopPct,
                markPrice = mark,
                indexPrice = premium?.indexPrice ?: live,
                fundingRate = premium?.fundingRate ?: 0.0,
                nextFundingTimeMs = premium?.nextFundingTimeMs ?: 0L,
                spreadPct = verifiedSpread,
                rankingScore = rankingScore,
                netRewardRisk = netRewardRisk
            ))
        }
        prices.putAll(livePrices)
        val trackedSymbols = ranked.take(250).map { it.optString("symbol") }.toSet()
        val trackedPremiums = allPremiums.filterKeys { it in trackedSymbols }
        val topVerified = verified.sortedByDescending { it.rankingScore }
            .distinctBy { it.symbol }
            .take(10)
        val funnel = ScanFunnel(
            eligibleContracts = ranked.size,
            fiveMinuteBarsAnalysed = outcomes.count { it.analysed },
            oneMinuteBarsAnalysed = oneMinuteOutcomes.count { it.analysed },
            fiveMinutePlans = fiveMinutePlans,
            oneMinutePlans = oneMinutePlans,
            uniqueSetups = preliminaryCandidates.size,
            liveExecutableSetups = verified.size,
            publishedSignals = topVerified.size
        )
        ScanResult(topVerified, prices, allowed.size, analysedCount, rejectionReasons, trackedPremiums, funnel)
        } finally {
            scanMutex.unlock()
        }
    }

    private fun closedCandles(raw: JSONArray): JSONArray {
        val out = JSONArray()
        val now = BinanceServerClock.nowMs()
        for (i in 0 until raw.length()) {
            val candle = raw.optJSONArray(i) ?: continue
            val closeTime = candle.optLong(6, 0L)
            if (SignalFreshnessPolicy.isCandleClosed(closeTime, now)) out.put(candle)
        }
        return out
    }

    private fun parseCandles(bars: JSONArray): List<OhlcCandle> =
        (0 until bars.length()).mapNotNull { i ->
            val k = bars.optJSONArray(i) ?: return@mapNotNull null
            runCatching {
                OhlcCandle(
                    k.getDouble(1), k.getDouble(2), k.getDouble(3), k.getDouble(4), k.getDouble(5),
                    k.optDouble(9, Double.NaN).takeIf { it.isFinite() },
                    k.optLong(6, 0L)
                )
            }.getOrNull()
        }

    private fun buildShortTermSignal(
        symbol: String,
        bars: JSONArray,
        spreadPct: Double,
        timeframeMinutes: Int,
        onReject: (String) -> Unit = {}
    ): Signal? {
        if (bars.length() < 30) {
            onReject("fewer than 30 completed candles")
            return null
        }
        val candles = parseCandles(bars)
        val plan = ShortTermMovementIntelligence.analyze(
            candles, spreadPct, timeframeMinutes, onReject, orderFlowMetrics(symbol)
        ) ?: return null
        val closeTime = bars.getJSONArray(bars.length() - 1).optLong(6, 0L)
        if (!SignalFreshnessPolicy.isCandleClosed(closeTime, BinanceServerClock.nowMs())) {
            onReject("source candle did not pass completed-candle time check")
            return null
        }
        return Signal(
            symbol = symbol,
            side = plan.side,
            score = plan.score,
            entry = plan.entry,
            target = plan.target,
            stop = plan.stop,
            stopPct = plan.stopPct,
            targetGrossPct = plan.targetGrossPct,
            reason = plan.reason,
            sourceCandleCloseTimeMs = closeTime,
            spreadPct = plan.spreadPct,
            targetNetPct = plan.expectedNetPct,
            timeframeMinutes = timeframeMinutes,
            expectedMovePerMinutePct = plan.expectedMovePerMinutePct,
            estimatedMinutesToTarget = plan.estimatedMinutesToTarget,
            speedLabel = plan.speedLabel,
            setupType = plan.setupType,
            rankingScore = OpportunityRankingPolicy.rankScore(
                plan.score,
                plan.expectedNetPct / (plan.stopPct + (NetProfitPolicy.estimatedRoundTripCostPct(plan.spreadPct) ?: NetProfitPolicy.ROUND_TRIP_FEE_PCT)).coerceAtLeast(0.05),
                plan.expectedNetPct, plan.spreadPct, plan.estimatedMinutesToTarget
            )
        )
    }

    private fun ema(v: List<Double>, period: Int): Double {
        if (v.size < period) return 0.0
        val k = 2.0 / (period + 1.0)
        var e = v.take(period).average()
        for (i in period until v.size) e = v[i] * k + e * (1.0 - k)
        return e
    }
}

private class PaperEngine private constructor(context: Context) {
    companion object {
        @Volatile private var shared: PaperEngine? = null
        fun get(context: Context): PaperEngine {
            val current = shared
            if (current != null) return current
            return synchronized(this) {
                shared ?: PaperEngine(context.applicationContext).also { shared = it }
            }
        }
    }

    private val prefs = context.applicationContext.getSharedPreferences("spled_paper_v1", Context.MODE_PRIVATE)
    private var realisedLedger: RealisedPnlLedger = loadRealisedLedger()
    private val validationStartedAtMs: Long = prefs.getLong("forward_validation_started_at_2918_order_flow", 0L)
        .takeIf { it > 0L } ?: System.currentTimeMillis().also {
            prefs.edit().putLong("forward_validation_started_at_2918_order_flow", it).apply()
        }

    fun forwardValidationStats(): ForwardValidationStats =
        ForwardValidationAnalyzer.calculate(history, validationStartedAtMs, START_CAPITAL, StrategyEpoch.ID)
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

    private fun loadRealisedLedger(): RealisedPnlLedger {
        val historyFallback = loadHistory()
        val total = prefs.getString("cumulative_realised_usdt", null)?.toDoubleOrNull()
            ?.takeIf { it.isFinite() } ?: historyFallback.sumOf { it.pnl }
        val savedEpoch = prefs.getString("strategy_realised_epoch", "") ?: ""
        val strategyTotal = if (savedEpoch == StrategyEpoch.ID) {
            prefs.getString("strategy_realised_pnl_usdt", null)?.toDoubleOrNull()
                ?.takeIf { it.isFinite() }
        } else null
        val strategyFallback = historyFallback.filter { it.strategyEpoch == StrategyEpoch.ID }.sumOf { it.pnl }
        return RealisedPnlLedger(total, strategyTotal ?: strategyFallback)
    }

    private fun loadPositions(): List<PaperPosition> = runCatching {
        val a = JSONArray(prefs.getString("positions", "[]"))
        (0 until a.length()).map { val o = a.getJSONObject(it); PaperPosition(
            o.getString("id"),o.getInt("slot"),o.getString("symbol"),o.getString("side"),
            o.getDouble("entry"),o.getDouble("qty"),o.getDouble("exposure"),o.getDouble("collateral"),
            o.getDouble("risk"),o.getDouble("stop"),o.getDouble("target"),o.getLong("opened"),
            o.getDouble("entryCost"),o.getDouble("fee"),o.getDouble("slip"),
            o.getDouble("last"),o.getDouble("peak"),o.optBoolean("minimumProfitArmed", o.optBoolean("targetReached")),
            o.optString("strategyEpoch", StrategyEpoch.LEGACY_ID),
            o.optLong("nextFundingTimeMs", 0L), o.optLong("lastFundingSettledAtMs", 0L),
            o.optDouble("fundingPnlUsdt", 0.0),
            o.optInt("timeframeMinutes", 5), o.optDouble("estimatedMinutesToTarget", 0.0)) }
    }.getOrDefault(emptyList())

    private fun loadHistory(): List<ClosedTrade> = runCatching {
        val a = JSONArray(prefs.getString("history", "[]"))
        (0 until a.length()).map { val o = a.getJSONObject(it); ClosedTrade(
            o.getString("symbol"),o.getString("side"),o.getDouble("entry"),o.getDouble("exit"),
            o.getDouble("pnl"),o.getString("reason"),o.getLong("closed"),
            o.optLong("opened", 0L), o.optDouble("notionalUsdt", 0.0),
            o.optString("strategyEpoch", StrategyEpoch.LEGACY_ID),
            o.optDouble("fundingPnlUsdt", 0.0), o.optLong("lastFundingSettledAtMs", 0L),
            o.optLong("nextFundingTimeMs", 0L), o.optInt("timeframeMinutes", 5),
            o.optDouble("estimatedMinutesToTarget", 0.0)) }
    }.getOrDefault(emptyList())

    @Synchronized fun reloadFromDisk() {
        positions = loadPositions()
        history = loadHistory()
        tradesToday = prefs.getInt("tradesToday", 0)
        realisedLedger = loadRealisedLedger()
    }

    private fun persist() {
        val p = JSONArray()
        positions.forEach { x -> p.put(JSONObject().put("id",x.id).put("slot",x.slot).put("symbol",x.symbol)
            .put("side",x.side).put("entry",x.entry).put("qty",x.qty).put("exposure",x.exposureUsdt)
            .put("collateral",x.collateralUsdt).put("risk",x.riskUsdt).put("stop",x.stop).put("target",x.target)
            .put("opened",x.openedAt).put("entryCost",x.entryCost).put("fee",x.feeRate).put("slip",x.slipRate)
            .put("last",x.lastPrice).put("peak",x.peakPrice).put("minimumProfitArmed",x.minimumProfitArmed)
            .put("strategyEpoch",x.strategyEpoch).put("nextFundingTimeMs",x.nextFundingTimeMs)
            .put("lastFundingSettledAtMs",x.lastFundingSettledAtMs).put("fundingPnlUsdt",x.fundingPnlUsdt)
            .put("timeframeMinutes",x.timeframeMinutes).put("estimatedMinutesToTarget",x.estimatedMinutesToTarget)) }
        val h = JSONArray()
        history.take(300).forEach { x -> h.put(JSONObject().put("symbol",x.symbol).put("side",x.side)
            .put("entry",x.entry).put("exit",x.exit).put("pnl",x.pnl).put("reason",x.reason)
            .put("closed",x.closedAt).put("opened",x.openedAt).put("notionalUsdt",x.notionalUsdt)
            .put("strategyEpoch",x.strategyEpoch).put("fundingPnlUsdt",x.fundingPnlUsdt)
            .put("lastFundingSettledAtMs",x.lastFundingSettledAtMs).put("nextFundingTimeMs",x.nextFundingTimeMs)
            .put("timeframeMinutes",x.timeframeMinutes).put("estimatedMinutesToTarget",x.estimatedMinutesToTarget)) }
        prefs.edit().putString("positions",p.toString()).putString("history",h.toString())
            .putInt("tradesToday",tradesToday)
            .putString("cumulative_realised_usdt", realisedLedger.totalRealisedUsdt.toString())
            .putString("strategy_realised_epoch", StrategyEpoch.ID)
            .putString("strategy_realised_pnl_usdt", realisedLedger.currentStrategyRealisedUsdt.toString())
            .putString("processed_signal_keys", processedSignalKeys.toList().takeLast(2_000).joinToString("\n"))
            .apply()
    }

    @Synchronized fun updatePrices(prices: Map<String, Double>) {
        positions = positions.map { p -> p.copy(lastPrice = prices[p.symbol] ?: p.lastPrice) }
        // Evaluate only positions whose mark price was refreshed in this update. Other
        // symbols may still have an old cached mark and must not be time-exited on it.
        manage(prices.keys)
        persist()
    }

    @Synchronized fun fundingCatchUpStartMs(symbol: String, nowMs: Long): Long? {
        val starts = mutableListOf<Long>()
        positions.filter { it.symbol == symbol }.forEach { p ->
            val dueAt = p.nextFundingTimeMs
            val openedAtExchange = BinanceServerClock.toExchangeTime(p.openedAt)
            if (dueAt > 0L && nowMs >= dueAt + 15_000L && openedAtExchange <= dueAt &&
                p.lastFundingSettledAtMs < dueAt) {
                starts.add(maxOf(openedAtExchange, p.lastFundingSettledAtMs + 1L))
            }
        }
        history.filter { it.symbol == symbol }.forEach { t ->
            val dueAt = t.nextFundingTimeMs
            val openedAtExchange = BinanceServerClock.toExchangeTime(t.openedAt)
            val closedAtExchange = BinanceServerClock.toExchangeTime(t.closedAt)
            if (dueAt > 0L && nowMs >= dueAt + 15_000L && openedAtExchange <= dueAt &&
                closedAtExchange >= dueAt && t.lastFundingSettledAtMs < dueAt) {
                starts.add(maxOf(openedAtExchange, t.lastFundingSettledAtMs + 1L))
            }
        }
        return starts.minOrNull()
    }

    @Synchronized fun applyFundingSettlements(
        symbol: String,
        settlements: List<FundingSettlement>,
        latestNextFundingTimeMs: Long
    ): Int {
        val ordered = settlements.filter { it.symbol == symbol }.sortedBy { it.fundingTimeMs }
        if (ordered.isEmpty()) return 0
        var applied = 0
        positions = positions.map { p ->
            if (p.symbol != symbol) return@map p
            var delta = 0.0
            var lastApplied = p.lastFundingSettledAtMs
            ordered.forEach { event ->
                if (event.fundingTimeMs > lastApplied && event.fundingTimeMs >= BinanceServerClock.toExchangeTime(p.openedAt) &&
                    event.fundingTimeMs <= BinanceServerClock.nowMs()) {
                    val cashflow = FundingSettlementPolicy.cashflowUsdt(p.side, p.qty, event.markPrice, event.fundingRate)
                    if (cashflow != null) { delta += cashflow; lastApplied = event.fundingTimeMs; applied++ }
                }
            }
            if (lastApplied == p.lastFundingSettledAtMs) p else p.copy(
                nextFundingTimeMs = maxOf(p.nextFundingTimeMs, latestNextFundingTimeMs),
                lastFundingSettledAtMs = lastApplied,
                fundingPnlUsdt = p.fundingPnlUsdt + delta
            )
        }
        var closedFundingDeltaTotal = 0.0
        var closedFundingDeltaStrategy = 0.0
        history = history.map { t ->
            if (t.symbol != symbol) return@map t
            var delta = 0.0
            var lastApplied = t.lastFundingSettledAtMs
            ordered.forEach { event ->
                if (event.fundingTimeMs > lastApplied && event.fundingTimeMs >= BinanceServerClock.toExchangeTime(t.openedAt) &&
                    event.fundingTimeMs <= BinanceServerClock.toExchangeTime(t.closedAt)) {
                    val qty = t.notionalUsdt / t.entry
                    val cashflow = FundingSettlementPolicy.cashflowUsdt(t.side, qty, event.markPrice, event.fundingRate)
                    if (cashflow != null) { delta += cashflow; lastApplied = event.fundingTimeMs; applied++ }
                }
            }
            if (lastApplied == t.lastFundingSettledAtMs) t else {
                closedFundingDeltaTotal += delta
                if (t.strategyEpoch == StrategyEpoch.ID) closedFundingDeltaStrategy += delta
                t.copy(
                    nextFundingTimeMs = maxOf(t.nextFundingTimeMs, latestNextFundingTimeMs),
                    lastFundingSettledAtMs = lastApplied,
                    fundingPnlUsdt = t.fundingPnlUsdt + delta,
                    pnl = t.pnl + delta
                )
            }
        }
        realisedLedger = RealisedPnlLedgerPolicy.addClosedFunding(
            realisedLedger, closedFundingDeltaTotal, closedFundingDeltaStrategy
        )
        persist()
        return applied
    }

    @Synchronized fun fundingReconciliationPending(nowMs: Long): Boolean =
        positions.any { p -> p.strategyEpoch == StrategyEpoch.ID &&
            p.nextFundingTimeMs > 0L && BinanceServerClock.toExchangeTime(p.openedAt) <= p.nextFundingTimeMs &&
            nowMs >= p.nextFundingTimeMs + 15_000L && p.lastFundingSettledAtMs < p.nextFundingTimeMs } ||
        history.any { t -> t.strategyEpoch == StrategyEpoch.ID &&
            t.nextFundingTimeMs > 0L && BinanceServerClock.toExchangeTime(t.openedAt) <= t.nextFundingTimeMs &&
            BinanceServerClock.toExchangeTime(t.closedAt) >= t.nextFundingTimeMs && nowMs >= t.nextFundingTimeMs + 15_000L &&
            t.lastFundingSettledAtMs < t.nextFundingTimeMs }

    @Synchronized fun enter(signals: List<Signal>) {
        val used = positions.map { it.symbol }.toMutableSet()
        val current = positions.toMutableList()
        for (s in signals) {
            if (current.size >= MAX_OPEN_POSITIONS) break
            val signalKey = SignalFreshnessPolicy.signalKey(s.symbol, s.sourceCandleCloseTimeMs) ?: continue
            if (s.nextFundingTimeMs <= BinanceServerClock.nowMs()) continue
            // Context adjustments only reorder the shortlist; they must not introduce
            // a new hard veto for a candidate that passed the unchanged base engine.
            if (signalKey in processedSignalKeys || s.baseScore < 60.0 || s.symbol in used) continue
            val slot = (1..MAX_OPEN_POSITIONS).firstOrNull { n -> current.none { it.slot == n } } ?: break
            val fee = NetProfitPolicy.FEE_PER_SIDE_RATE
            val slip = NetProfitPolicy.effectiveSlippageRate(s.spreadPct) ?: continue
            val exposure = SLOT_CAP
            val collateral = exposure
            // Signal.entry is the single verified ask/bid entry including residual slippage.
            val entry = s.entry
            val target = NetProfitPolicy.marketPriceForNetTarget(
                s.side, entry, s.targetNetPct, fee, slip
            ) ?: continue
            val qty = exposure / (entry * USDT_TO_USD_ESTIMATE)
            if (SignalFreshnessPolicy.riskAmount(entry, s.stop, s.side, qty) == null) continue
            val adverseStopFill = if (s.side == "LONG") s.stop * (1.0 - slip) else s.stop * (1.0 + slip)
            val lossDistance = if (s.side == "LONG") entry - adverseStopFill else adverseStopFill - entry
            if (!lossDistance.isFinite() || lossDistance <= 0.0) continue
            val stopExitFee = adverseStopFill * qty * USDT_TO_USD_ESTIMATE * fee
            val risk = lossDistance * qty * USDT_TO_USD_ESTIMATE + exposure * fee + stopExitFee
            // Keep the structural stop-loss estimate for reporting and P&L accounting,
            // but do not reject technically valid signals against fixed INR/percentage
            // per-trade or aggregate risk budgets. Capital usage is bounded by slot exposure. 
            if (!risk.isFinite() || risk <= 0.0) continue
            current.add(PaperPosition(UUID.randomUUID().toString(),slot,s.symbol,s.side,entry,qty,exposure,
                collateral,risk,s.stop,target,System.currentTimeMillis(),exposure*fee,fee,slip,
                s.markPrice,s.markPrice,false,StrategyEpoch.ID,s.nextFundingTimeMs,0L,0.0,
                s.timeframeMinutes,s.estimatedMinutesToTarget))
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
            p.qty * USDT_TO_USD_ESTIMATE
        val exitNotionalUsd = estimatedExit * p.qty * USDT_TO_USD_ESTIMATE
        val exitFee = exitNotionalUsd * p.feeRate
        return gross - p.entryCost - exitFee + p.fundingPnlUsdt
    }

    private fun manage(updatedSymbols: Set<String>) {
        val survivors = mutableListOf<PaperPosition>()
        val closed = mutableListOf<ClosedTrade>()
        val nowMs = System.currentTimeMillis()
        for (p in positions) {
            if (p.symbol !in updatedSymbols) {
                survivors.add(p)
                continue
            }
            val peak = if (p.side == "LONG") max(p.peakPrice, p.lastPrice) else min(p.peakPrice, p.lastPrice)
            val minimumProfitTarget = NetProfitPolicy.marketPriceForNetTarget(
                p.side, p.entry, NetProfitPolicy.MIN_NET_PROFIT_PCT, p.feeRate, p.slipRate
            )
            val validProfitFloor = minimumProfitTarget?.let { floorPrice ->
                if (p.side == "LONG") p.stop < floorPrice && floorPrice < p.target
                else p.target < floorPrice && floorPrice < p.stop
            } ?: false
            val minimumProfitTouched = validProfitFloor && minimumProfitTarget?.let { floorPrice ->
                if (p.side == "LONG") p.lastPrice >= floorPrice else p.lastPrice <= floorPrice
            } == true
            val trigger = PaperExitDecisionPolicy.decide(
                side = p.side,
                markPrice = p.lastPrice,
                structuralStop = p.stop,
                plannedTarget = p.target,
                minimumProfitTarget = minimumProfitTarget.takeIf { validProfitFloor },
                minimumProfitArmed = p.minimumProfitArmed,
                openedAtMs = p.openedAt,
                nowMs = nowMs
            )
            val updated = p.copy(
                peakPrice = peak,
                minimumProfitArmed = p.minimumProfitArmed || minimumProfitTouched
            )
            val reason = when (trigger) {
                PaperExitTrigger.STRUCTURAL_STOP -> "Protective structural stop · invalidation"
                PaperExitTrigger.PRICE_TARGET -> "Planned extension target reached · actual net includes fees, slippage and funding"
                PaperExitTrigger.MINIMUM_PROFIT_LOCK -> "Minimum +0.40% net floor reached again after extension retraced"
                PaperExitTrigger.MAX_HOLD_TIME -> "Maximum 15-minute holding time reached"
                null -> null
            }
            if (reason != null) {
                val exit = if (updated.side == "LONG") updated.lastPrice * (1.0 - updated.slipRate)
                    else updated.lastPrice * (1.0 + updated.slipRate)
                val gross = (if (updated.side == "LONG") exit - updated.entry else updated.entry - exit) *
                    updated.qty * USDT_TO_USD_ESTIMATE
                val exitNotional = exit * updated.qty * USDT_TO_USD_ESTIMATE
                val exitFee = exitNotional * updated.feeRate
                closed.add(ClosedTrade(
                    updated.symbol, updated.side, updated.entry, exit,
                    gross - updated.entryCost - exitFee + updated.fundingPnlUsdt, reason, System.currentTimeMillis(),
                    updated.openedAt, updated.entry * updated.qty, updated.strategyEpoch,
                    updated.fundingPnlUsdt, updated.lastFundingSettledAtMs, updated.nextFundingTimeMs,
                    updated.timeframeMinutes, updated.estimatedMinutesToTarget
                ))
            } else {
                survivors.add(updated)
            }
        }
        if (closed.isNotEmpty()) {
            realisedLedger = RealisedPnlLedgerPolicy.addClosedTrades(
                realisedLedger, closed, StrategyEpoch.ID
            )
            history = (closed.reversed() + history).take(300)
        }
        positions = survivors
    }

    @Synchronized fun close(p: PaperPosition) {
        val exit = if (p.side == "LONG") p.lastPrice * (1.0 - p.slipRate)
            else p.lastPrice * (1.0 + p.slipRate)
        val pnl = mark(p)
        val closedTrade = ClosedTrade(
            p.symbol, p.side, p.entry, exit, pnl, "Manual paper close", System.currentTimeMillis(),
            p.openedAt, p.entry * p.qty, p.strategyEpoch,
            p.fundingPnlUsdt, p.lastFundingSettledAtMs, p.nextFundingTimeMs,
            p.timeframeMinutes, p.estimatedMinutesToTarget
        )
        realisedLedger = RealisedPnlLedgerPolicy.addClosedTrades(
            realisedLedger, listOf(closedTrade), StrategyEpoch.ID
        )
        history = (listOf(closedTrade) + history).take(300)
        positions = positions.filterNot { it.id == p.id }
        persist()
    }
    fun unrealised(): Double = positions.sumOf { mark(it) }
    fun realised(): Double = realisedLedger.totalRealisedUsdt
    fun currentStrategyNetPnl(): Double =
        realisedLedger.currentStrategyRealisedUsdt +
            positions.filter { it.strategyEpoch == StrategyEpoch.ID }.sumOf { mark(it) }
    fun dailyPnl(): Double {
        val calendar = java.util.Calendar.getInstance()
        calendar.set(java.util.Calendar.HOUR_OF_DAY, 0)
        calendar.set(java.util.Calendar.MINUTE, 0)
        calendar.set(java.util.Calendar.SECOND, 0)
        calendar.set(java.util.Calendar.MILLISECOND, 0)
        val dayStartMs = calendar.timeInMillis
        val closedToday = history.filter { it.closedAt >= dayStartMs }.sumOf { it.pnl }
        val openedTodayUnrealised = positions.filter { it.openedAt >= dayStartMs }.sumOf { mark(it) }
        return closedToday + openedTodayUnrealised
    }
    fun openRisk(): Double = positions.sumOf { it.riskUsdt }
    @Synchronized fun reset() { positions = emptyList(); history = emptyList(); tradesToday = 0; realisedLedger = RealisedPnlLedger(); processedSignalKeys.clear(); persist() }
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
    private val liveContractPrices = ConcurrentHashMap<String, LiveTickerPrice>()
    private val liveFuturesPremiums = ConcurrentHashMap<String, FuturesPremium>()
    private val lastPositionMarkAt = ConcurrentHashMap<String, Long>()
    private val fundingSyncInFlight = ConcurrentHashMap.newKeySet<String>()
    private val fundingRetryAfterMs = ConcurrentHashMap<String, Long>()
    @Volatile private var lastPricePersistAt: Long = 0L
    @Volatile private var lastPremiumPersistAt: Long = 0L

    override fun onCreate() {
        super.onCreate()
        paper = PaperEngine.get(this)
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
                while (kotlinx.coroutines.currentCoroutineContext().isActive) {
                    try {
                        val result = BinancePublic.scan(
                            context = this@TradingForegroundService,
                            onUniverseReady = { universe ->
                                val chartSymbol = getSharedPreferences("spled_bg_status", MODE_PRIVATE)
                                    .getString("chart_symbol", "BTCUSDT") ?: "BTCUSDT"
                                startTickerMonitor((paper.positions.map { it.symbol } + chartSymbol + universe.keys.toList()).distinct())
                            },
                            onProgress = { completed, total ->
                                getSharedPreferences("spled_bg_status", MODE_PRIVATE).edit()
                                    .putInt("scan_progress", completed).putInt("scan_total", total).apply()
                                if (completed % 25 == 0 || completed == total) {
                                    val progressNote = "Deep scan $completed/$total contracts"
                                    getSystemService(NotificationManager::class.java)
                                        .notify(NOTIFICATION_ID, notification(progressNote))
                                }
                            }
                        )
                        paper.updatePrices(result.futuresPremiums.mapValues { it.value.markPrice })
                        paper.enter(result.signals)
                        val chartSymbol = getSharedPreferences("spled_bg_status", MODE_PRIVATE)
                            .getString("chart_symbol", "BTCUSDT") ?: "BTCUSDT"
                        startTickerMonitor((paper.positions.map { it.symbol } + chartSymbol + result.prices.keys).distinct())
                        val note = "Virtual active · ${result.discovered} eligible · ${result.analysed} analysed · ${result.signals.size} fresh signals · ${paper.positions.size}/$MAX_OPEN_POSITIONS positions · protective stops on"
                        val funnelJson = JSONObject()
                            .put("eligible", result.funnel.eligibleContracts)
                            .put("fiveMinuteBars", result.funnel.fiveMinuteBarsAnalysed)
                            .put("oneMinuteBars", result.funnel.oneMinuteBarsAnalysed)
                            .put("fiveMinutePlans", result.funnel.fiveMinutePlans)
                            .put("oneMinutePlans", result.funnel.oneMinutePlans)
                            .put("uniqueSetups", result.funnel.uniqueSetups)
                            .put("executable", result.funnel.liveExecutableSetups)
                            .put("published", result.funnel.publishedSignals)
                        val rejectionJson = JSONObject()
                        result.rejectionReasons.forEach { (reason, count) -> rejectionJson.put(reason, count) }
                        getSharedPreferences("spled_bg_status", MODE_PRIVATE).edit()
                            .putString("status", note).putLong("updated", System.currentTimeMillis())
                            .putInt("discovered", result.discovered).putInt("analysed", result.analysed)
                            .putString("scan_funnel", funnelJson.toString())
                            .putString("scan_rejections", rejectionJson.toString())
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
        val monitorStartedAt = System.currentTimeMillis()
        paper.positions.forEach { lastPositionMarkAt[it.symbol] = monitorStartedAt }
        tickerReconnectJob?.cancel()
        tickerSocket?.cancel()
        lastTickerAt = 0L
        lastTickerConnectAttemptAt = 0L
        tickerRetryDelayMs = 5_000L
        if (tickerSymbols.isEmpty()) return
        tickerReconnectJob = serviceScope.launch {
            while (kotlinx.coroutines.currentCoroutineContext().isActive) {
                val now = System.currentTimeMillis()
                val stalePositionFeed = paper.positions.any { position ->
                    val lastMarkAt = lastPositionMarkAt[position.symbol] ?: lastTickerConnectAttemptAt
                    lastMarkAt > 0L && now - lastMarkAt > 15_000L
                }
                val stale = lastTickerAt == 0L || now - lastTickerAt > 30_000L || stalePositionFeed
                val retryReady = lastTickerConnectAttemptAt == 0L ||
                    now - lastTickerConnectAttemptAt >= tickerRetryDelayMs
                if (stale && retryReady) {
                    lastTickerConnectAttemptAt = now
                    lastTickerAt = now // grace window while the socket opens and its first tick arrives
                    paper.positions.forEach { lastPositionMarkAt[it.symbol] = now }
                    tickerSocket?.cancel()
                    tickerSocket = BinancePublic.connectTickerStream(
                        tickerSymbols,
                        onPrice = { symbol, price ->
                            val now = System.currentTimeMillis()
                            lastTickerAt = now
                            tickerRetryDelayMs = 5_000L
                            liveContractPrices[symbol] = LiveTickerPrice(price, now)
                            if (now - lastPricePersistAt >= 1_000L) {
                                lastPricePersistAt = now
                                val payload = JSONObject()
                                liveContractPrices.forEach { (key, value) ->
                                    payload.put(key, JSONObject()
                                        .put("price", value.price)
                                        .put("updatedAt", value.updatedAtMs))
                                }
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
                                lastPositionMarkAt[symbol] = now
                                paper.updatePrices(mapOf(symbol to premium.markPrice))
                            }
                            val fundingStart = paper.fundingCatchUpStartMs(symbol, BinanceServerClock.nowMs())
                            if (fundingStart != null && now >= (fundingRetryAfterMs[symbol] ?: 0L) &&
                                fundingSyncInFlight.add(symbol)
                            ) {
                                serviceScope.launch {
                                    try {
                                        val settlements = BinancePublic.fetchFundingSettlements(
                                            symbol, fundingStart, BinanceServerClock.nowMs()
                                        )
                                        val applied = paper.applyFundingSettlements(
                                            symbol, settlements, premium.nextFundingTimeMs
                                        )
                                        if (applied > 0 && paper.fundingCatchUpStartMs(
                                                symbol, BinanceServerClock.nowMs()
                                            ) == null
                                        ) {
                                            fundingRetryAfterMs.remove(symbol)
                                            getSharedPreferences("spled_bg_status", MODE_PRIVATE).edit()
                                                .putString("funding_status", "Funding settlements reconciled · " + symbol)
                                                .apply()
                                        } else {
                                            fundingRetryAfterMs[symbol] = System.currentTimeMillis() + 60_000L
                                            getSharedPreferences("spled_bg_status", MODE_PRIVATE).edit()
                                                .putString("funding_status", "Funding settlement pending confirmation · " + symbol)
                                                .apply()
                                        }
                                    } catch (e: Exception) {
                                        fundingRetryAfterMs[symbol] = System.currentTimeMillis() + 60_000L
                                        getSharedPreferences("spled_bg_status", MODE_PRIVATE).edit()
                                            .putString("funding_status", "Funding history sync pending · " + (e.message?.take(70) ?: "network issue"))
                                            .apply()
                                    } finally {
                                        fundingSyncInFlight.remove(symbol)
                                    }
                                }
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
        val engine = PaperEngine.get(this)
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
    var scanProgress by remember { mutableIntStateOf(0) }
    var scanTotal by remember { mutableIntStateOf(0) }
    var trackedSymbols by remember { mutableStateOf(emptyList<String>()) }
    var livePrices by remember { mutableStateOf(emptyMap<String, Double>()) }
    var futuresPremiums by remember { mutableStateOf(emptyMap<String, FuturesPremium>()) }
    var tickerState by remember { mutableStateOf("USDⓈ-M ticker waiting for scan") }
    var orderFlowState by remember { mutableStateOf("Order flow · waiting for scan") }
    var updated by remember { mutableStateOf("—") }
    var running by remember { mutableStateOf(false) }
    var feedLive by remember { mutableStateOf(false) }
    var fundingStatus by remember { mutableStateOf("Funding settlement status · waiting for market data") }
    var lastRestSuccessAtMs by remember { mutableLongStateOf(0L) }
    var scanning by remember { mutableStateOf(false) }
    var reconnectRequested by remember { mutableStateOf(false) }
    var showHistory by remember { mutableStateOf(false) }
    var mode by remember { mutableStateOf("VIRTUAL") }
    var selectedSymbol by remember { mutableStateOf("BTCUSDT") }
    var interval by remember { mutableStateOf("5m") }
    var candles by remember { mutableStateOf(emptyList<OhlcCandle>()) }
    var chartError by remember { mutableStateOf("") }
    var rejectionReasons by remember { mutableStateOf(emptyMap<String, Int>()) }
    var scanFunnel by remember { mutableStateOf<ScanFunnel?>(null) }
    val scope = rememberCoroutineScope()
    var selectedPage by remember { mutableIntStateOf(0) }
    val manualSizingPrefs = remember {
        context.getSharedPreferences("spled_manual_live_sizing", Context.MODE_PRIVATE)
    }
    var usdtInrRateText by remember {
        mutableStateOf(manualSizingPrefs.getString("usdt_inr", "") ?: "")
    }
    var activeLiveMarginInrText by remember {
        mutableStateOf(manualSizingPrefs.getString("active_margin_inr", "0") ?: "0")
    }
    var aggregateLiveRiskInrText by remember {
        mutableStateOf(manualSizingPrefs.getString("aggregate_risk_inr", "0") ?: "0")
    }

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
        scanProgress = 0
        scanTotal = 0
        signals = emptyList()
        rejectionReasons = emptyMap()
        scanFunnel = null
        status = "Connecting to Binance USDⓈ-M and loading the contract universe…"
        try {
            val result = BinancePublic.scan(
                context = context,
                onUniverseReady = { universe ->
                    scope.launch {
                        discovered = universe.size
                        trackedSymbols = universe.keys.toList()
                        status = "Universe ready · ${universe.size} contracts · analysing 5m and 1m candles…"
                    }
                },
                onProgress = { completed, total ->
                    context.getSharedPreferences("spled_bg_status", Context.MODE_PRIVATE).edit()
                        .putInt("scan_progress", completed).putInt("scan_total", total).apply()
                    if (completed % 10 == 0 || completed == total) {
                        scope.launch {
                            scanProgress = maxOf(scanProgress, completed)
                            scanTotal = total
                        }
                    }
                }
            )
            signals = result.signals
            futuresPremiums = result.futuresPremiums
            discovered = result.discovered
            analysed = result.analysed
            rejectionReasons = result.rejectionReasons
            scanFunnel = result.funnel
            val funnelJson = JSONObject()
                .put("eligible", result.funnel.eligibleContracts)
                .put("fiveMinuteBars", result.funnel.fiveMinuteBarsAnalysed)
                .put("oneMinuteBars", result.funnel.oneMinuteBarsAnalysed)
                .put("fiveMinutePlans", result.funnel.fiveMinutePlans)
                .put("oneMinutePlans", result.funnel.oneMinutePlans)
                .put("uniqueSetups", result.funnel.uniqueSetups)
                .put("executable", result.funnel.liveExecutableSetups)
                .put("published", result.funnel.publishedSignals)
            val rejectionJson = JSONObject()
            result.rejectionReasons.forEach { (reason, count) -> rejectionJson.put(reason, count) }
            context.getSharedPreferences("spled_bg_status", Context.MODE_PRIVATE).edit()
                .putString("scan_funnel", funnelJson.toString())
                .putString("scan_rejections", rejectionJson.toString())
                .putLong("scan_updated", System.currentTimeMillis()).apply()
            trackedSymbols = result.prices.keys.toList()
            engine.updatePrices(result.futuresPremiums.mapValues { it.value.markPrice })
            if (running && mode == "VIRTUAL") engine.enter(signals)
            lastRestSuccessAtMs = System.currentTimeMillis()
            apiStatus = "Connected · USDⓈ-M perpetual public data"
            updated = SimpleDateFormat("HH:mm:ss",Locale.getDefault()).format(Date())
            scanProgress = scanTotal
            status = if (signals.isEmpty()) {
                "Scan complete · no executable setup passed · ${result.funnel.uniqueSetups} technical candidates · ${result.funnel.liveExecutableSetups} executable checks"
            } else {
                "${signals.size} verified signals · ${if (running) "Auto paper active" else "Paused"}"
            }
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            apiStatus = if (e is BinancePublic.ScanAlreadyRunningException) "Scanner busy" else "Connection error"
            status = e.message?.take(160) ?: "Market data request failed"
        } finally { scanning = false }
    }

    // Background auto-trading is owned by TradingForegroundService, not the Compose lifecycle.

    // Reflect state written by the foreground service while this screen is open.
    LaunchedEffect(Unit) {
        while (true) {
            // PaperEngine is a process-wide singleton shared with TradingForegroundService.
            // Its Compose state is already observable here; avoid reparsing wallet/history JSON
            // from SharedPreferences on the main thread every second.
            val bgPrefs = context.getSharedPreferences("spled_bg_status", Context.MODE_PRIVATE)
            running = bgPrefs.getBoolean("running", false)
            scanProgress = bgPrefs.getInt("scan_progress", scanProgress)
            scanTotal = bgPrefs.getInt("scan_total", scanTotal)
            tickerState = bgPrefs.getString("ticker_state", tickerState) ?: tickerState
            orderFlowState = bgPrefs.getString("order_flow_state", orderFlowState) ?: orderFlowState
            fundingStatus = bgPrefs.getString("funding_status", "Funding settlement monitor · active") ?: "Funding settlement monitor · active"
            val savedFunnel = runCatching {
                JSONObject(bgPrefs.getString("scan_funnel", "{}") ?: "{}")
            }.getOrNull()
            if (!scanning && savedFunnel != null && savedFunnel.length() > 0) {
                scanFunnel = ScanFunnel(
                    eligibleContracts = savedFunnel.optInt("eligible"),
                    fiveMinuteBarsAnalysed = savedFunnel.optInt("fiveMinuteBars"),
                    oneMinuteBarsAnalysed = savedFunnel.optInt("oneMinuteBars"),
                    fiveMinutePlans = savedFunnel.optInt("fiveMinutePlans"),
                    oneMinutePlans = savedFunnel.optInt("oneMinutePlans"),
                    uniqueSetups = savedFunnel.optInt("uniqueSetups"),
                    liveExecutableSetups = savedFunnel.optInt("executable"),
                    publishedSignals = savedFunnel.optInt("published")
                )
            }
            val savedRejections = runCatching {
                JSONObject(bgPrefs.getString("scan_rejections", "{}") ?: "{}")
            }.getOrNull()
            if (!scanning && savedRejections != null && savedRejections.length() > 0) {
                rejectionReasons = buildMap {
                    savedRejections.keys().forEach { key -> put(key, savedRejections.optInt(key)) }
                }
            }
            val nowMs = System.currentTimeMillis()
            val liveTickAt = bgPrefs.getLong("last_tick", 0L)
            val priceJson = runCatching { JSONObject(bgPrefs.getString("live_prices", "{}") ?: "{}") }.getOrNull()
            if (priceJson != null) {
                val next = mutableMapOf<String, Double>()
                priceJson.keys().forEach { key ->
                    val row = priceJson.optJSONObject(key)
                    // Only the timestamped payload format is trusted. Legacy scalar values
                    // are discarded until a new per-symbol WebSocket tick is received.
                    val px = row?.optDouble("price", Double.NaN) ?: Double.NaN
                    val updatedAt = row?.optLong("updatedAt", 0L) ?: 0L
                    if (px.isFinite() && px > 0.0 &&
                        LiveMarketDataFreshnessPolicy.isFresh(updatedAt, nowMs)
                    ) next[key] = px
                }
                // Empty means every persisted tick has expired; never keep an old chart price visible.
                livePrices = next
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
                    val tickAt = value.optLong("updatedAt", 0L)
                    if (mark.isFinite() && index.isFinite() && funding.isFinite() && nextFunding > 0L &&
                        LiveMarketDataFreshnessPolicy.isFresh(tickAt, nowMs)
                    ) {
                        nextPremiums[key] = FuturesPremium(mark, index, funding, nextFunding, tickAt)
                    }
                }
                // Expire stale mark/index/funding data instead of preserving it as if still live.
                futuresPremiums = nextPremiums
            }
            if (liveTickAt > 0L) {
                updated = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(liveTickAt))
            }
            feedLive = liveTickAt > 0L && LiveMarketDataFreshnessPolicy.isFresh(liveTickAt, nowMs)
            apiStatus = when {
                running && feedLive -> "Background paper · market feed live"
                running -> "Background active · waiting for fresh feed"
                feedLive -> "Public market feed live · auto paper paused"
                lastRestSuccessAtMs > 0L && nowMs - lastRestSuccessAtMs <= 90_000L ->
                    "Public REST connected · live stream idle"
                else -> "Not connected"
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
                        Text("USDⓈ-M FUTURES INTELLIGENCE · by Sampad · v2.9.20", fontSize = 9.sp, color = Gold)
                    }
                    Column(horizontalAlignment = Alignment.End) {
                        Text(if (running && feedLive) "● PAPER LIVE" else if (running) "● FEED WAIT" else "● PAUSED", color = if (running && feedLive) Green else Muted, fontSize = 10.sp, fontWeight = FontWeight.Bold)
                        Text(apiStatus, color = Muted, fontSize = 8.sp, maxLines = 1)
                        Text(orderFlowState, color = Muted, fontSize = 7.sp, maxLines = 1)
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
                                    MetricCard("Today's P&L", if (mode == "VIRTUAL") usd(engine.dailyPnl()) else "—", Modifier.weight(1f), if (mode == "VIRTUAL") engine.dailyPnl() >= 0 else null)
                                    MetricCard("Open positions", "${engine.positions.size} / 5", Modifier.weight(1f))
                                } }
                                item { ChartPanel(selectedSymbol, interval, candles, chartError, livePrices[selectedSymbol], futuresPremiums[selectedSymbol], tickerState, { interval = it }, { selectedSymbol = it }) }
                                item { SignalPanel(signals) }
                                item {
                                    if (scanning) {
                                        Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
                                            if (scanTotal > 0) {
                                                LinearProgressIndicator(
                                                    progress = (scanProgress.toFloat() / scanTotal).coerceIn(0f, 1f),
                                                    modifier = Modifier.fillMaxWidth()
                                                )
                                                Text("Deep scan $scanProgress / $scanTotal contracts", color = Gold, fontSize = 10.sp)
                                            } else {
                                                LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
                                                Text("Connecting and loading market universe…", color = Gold, fontSize = 10.sp)
                                            }
                                        }
                                    }
                                    Text("$status · Live price tick $updated", color = Muted, fontSize = 10.sp)
                                }
                                item {
                                    PremiumCard("SCAN DIAGNOSTICS", "See whether signals were absent or failed live execution checks") {
                                        val funnel = scanFunnel
                                        if (funnel == null) {
                                            Text("Run a market scan to populate the candidate funnel and rejection reasons.", color = Muted, fontSize = 10.sp)
                                        } else {
                                            Text("Eligible ${funnel.eligibleContracts} · 5m analysed ${funnel.fiveMinuteBarsAnalysed} · 1m analysed ${funnel.oneMinuteBarsAnalysed}", color = Muted, fontSize = 10.sp)
                                            Text("5m plans ${funnel.fiveMinutePlans} · 1m plans ${funnel.oneMinutePlans} · unique setups ${funnel.uniqueSetups}", color = Muted, fontSize = 10.sp)
                                            Text("Live executable ${funnel.liveExecutableSetups} · published ${funnel.publishedSignals}", color = if (funnel.publishedSignals > 0) Green else Gold, fontSize = 10.sp, fontWeight = FontWeight.Bold)
                                            if (signals.isEmpty()) Text("No signal is fabricated by relaxing structure, fee, spread or wrong-way checks.", color = Color(0xFFFFD58A), fontSize = 9.sp)
                                            rejectionReasons.toList().sortedByDescending { it.second }.take(4).forEach { (reason, count) ->
                                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                                    Text(reason, color = Muted, fontSize = 9.sp, modifier = Modifier.weight(1f))
                                                    Text(count.toString(), color = Color.White, fontSize = 9.sp)
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                            1 -> {
                                item { PageHeading("Markets", "Live prices, charts and opportunities") }
                                item { ChartPanel(selectedSymbol, interval, candles, chartError, livePrices[selectedSymbol], futuresPremiums[selectedSymbol], tickerState, { interval = it }, { selectedSymbol = it }) }
                                item {
                                    PremiumCard("MARKET SCANNER", "Universe $discovered · Deep analysis ${if (scanning || (scanTotal > 0 && scanProgress < scanTotal)) "$scanProgress/$scanTotal" else "$analysed"} · Ticker monitor ${trackedSymbols.size}") {
                                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) { Text("API status", color = Muted); Text(apiStatus, color = Green, fontSize = 11.sp) }
                                        Button(onClick = { scope.launch { doScan() } }, enabled = !scanning, modifier = Modifier.fillMaxWidth()) { Text(if (scanning) "Deep scanning…" else "Run full market scan") }
                                        if (scanning) {
                                            if (scanTotal > 0) {
                                                LinearProgressIndicator(
                                                    progress = (scanProgress.toFloat() / scanTotal).coerceIn(0f, 1f),
                                                    modifier = Modifier.fillMaxWidth()
                                                )
                                                Text("Deep scanning contracts: $scanProgress / $scanTotal", color = Gold, fontSize = 10.sp)
                                            } else {
                                                LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
                                                Text("Connecting to Binance and loading universe…", color = Gold, fontSize = 10.sp)
                                            }
                                        }
                                    }
                                }
                                item { SignalPanel(signals) }
                                item { PremiumCard("SCAN FUNNEL", "Track exactly where signals are lost") {
                                    val funnel = scanFunnel
                                    if (funnel == null) {
                                        Text("Run a scan to populate the candidate funnel.", color = Muted, fontSize = 11.sp)
                                    } else {
                                        Text("Eligible ${funnel.eligibleContracts} · 5m analysed ${funnel.fiveMinuteBarsAnalysed} · 1m analysed ${funnel.oneMinuteBarsAnalysed}", color = Muted, fontSize = 10.sp)
                                        Text("5m plans ${funnel.fiveMinutePlans} · 1m plans ${funnel.oneMinutePlans} · unique ${funnel.uniqueSetups}", color = Muted, fontSize = 10.sp)
                                        Text("Live executable ${funnel.liveExecutableSetups} · published ${funnel.publishedSignals}", color = if (funnel.publishedSignals > 0) Green else Gold, fontSize = 11.sp, fontWeight = FontWeight.Bold)
                                    }
                                } }
                                item { PremiumCard("REJECTION DIAGNOSTICS", "Exact reasons candidates did not qualify") {
                                    if (rejectionReasons.isEmpty()) Text("Run a scan to populate diagnostics.", color = Muted, fontSize = 11.sp)
                                    rejectionReasons.toList().sortedByDescending { it.second }.take(12).forEach { (reason, count) ->
                                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                            Text(reason, color = Muted, fontSize = 10.sp, modifier = Modifier.weight(1f))
                                            Text(count.toString(), color = Color.White, fontSize = 10.sp)
                                        }
                                    }
                                } }
                            }
                            2 -> {
                                item { PageHeading("Portfolio", "Virtual positions and performance") }
                                item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { MetricCard("Realised P&L", usd(engine.realised()), Modifier.weight(1f), engine.realised() >= 0); MetricCard("Unrealised P&L", usd(engine.unrealised()), Modifier.weight(1f), engine.unrealised() >= 0) } }
                                item {
                                    val validation = engine.forwardValidationStats()
                                    val netAccountPnl = engine.currentStrategyNetPnl()
                                    val fundingPending = engine.fundingReconciliationPending(BinanceServerClock.nowMs())
                                    val evidenceGate = ForwardEvidenceGatePolicy.evaluate(
                                        validation, fundingPending, netAccountPnl
                                    )
                                    val sampleGate = evidenceGate.passed
                                    PremiumCard("FORWARD PAPER VALIDATION · ${StrategyEpoch.LABEL}",
                                        "New strategy-only sample · earlier strategy trades excluded") {
                                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                            MetricCard("Closed trades", validation.trades.toString(), Modifier.weight(1f))
                                            MetricCard("Win rate", validation.winRatePct?.let { "%.1f%%".format(it) } ?: "—", Modifier.weight(1f))
                                            MetricCard("Avg net / trade", validation.averageNetPct?.let { "%+.3f%%".format(it) } ?: "—", Modifier.weight(1f))
                                        }
                                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                            MetricCard("Profit factor", validation.profitFactor?.let { "%.2f".format(it) } ?: if (validation.wins > 0 && validation.losses == 0) "n/a · no losses" else "—", Modifier.weight(1f))
                                            MetricCard("Closed-trade DD", validation.closedTradeDrawdownPct?.let { "%.2f%%".format(it) } ?: "—", Modifier.weight(1f))
                                        }
                                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                            MetricCard("2.9.18 net P&L", usd(netAccountPnl), Modifier.weight(1f), netAccountPnl >= 0.0)
                                            MetricCard("Open positions", "${engine.positions.size}/$MAX_OPEN_POSITIONS", Modifier.weight(1f))
                                        }
                                        Text("LONG ${validation.long.trades}/30 · ${validation.long.winRatePct?.let { "%.1f%%".format(it) } ?: "n/a"} wins    SHORT ${validation.short.trades}/30 · ${validation.short.winRatePct?.let { "%.1f%%".format(it) } ?: "n/a"} wins", color = Muted, fontSize = 10.sp)
                                        Text("1m QUICK · ${validation.oneMinute.trades} trades · WR ${validation.oneMinute.winRatePct?.let { "%.1f%%".format(it) } ?: "—"} · net ${validation.oneMinute.averageNetPct?.let { "%+.3f%%".format(it) } ?: "—"} · PF ${validation.oneMinute.profitFactor?.let { "%.2f".format(it) } ?: "—"}", color = Gold, fontSize = 9.sp)
                                        Text("1m ETA/actual ${validation.oneMinute.averageEstimatedTargetMinutes?.let { "%.1f".format(it) } ?: "—"}/${validation.oneMinute.averageActualHoldingMinutes?.let { "%.1f".format(it) } ?: "—"} min · mean ETA error ${validation.oneMinute.meanAbsoluteEtaErrorMinutes?.let { "%.1f".format(it) } ?: "—"} min", color = Muted, fontSize = 8.sp)
                                        Text("5m MAIN · ${validation.fiveMinute.trades} trades · WR ${validation.fiveMinute.winRatePct?.let { "%.1f%%".format(it) } ?: "—"} · net ${validation.fiveMinute.averageNetPct?.let { "%+.3f%%".format(it) } ?: "—"} · PF ${validation.fiveMinute.profitFactor?.let { "%.2f".format(it) } ?: "—"}", color = Gold, fontSize = 9.sp)
                                        Text("5m ETA/actual ${validation.fiveMinute.averageEstimatedTargetMinutes?.let { "%.1f".format(it) } ?: "—"}/${validation.fiveMinute.averageActualHoldingMinutes?.let { "%.1f".format(it) } ?: "—"} min · mean ETA error ${validation.fiveMinute.meanAbsoluteEtaErrorMinutes?.let { "%.1f".format(it) } ?: "—"} min", color = Muted, fontSize = 8.sp)
                                        evidenceGate.segments.forEach { segment ->
                                            Text(
                                                "${segment.label} · ${segment.trades}/100 · wins ${segment.winRatePct?.let { "%.1f%%".format(it) } ?: "—"} · 95% Wilson lower bound ${segment.wilsonLowerBoundPct?.let { "%.1f%%".format(it) } ?: "—"} · avg net ${segment.averageNetPct?.let { "%+.3f%%".format(it) } ?: "—"}",
                                                color = if (segment.passed) Green else Muted, fontSize = 8.sp
                                            )
                                        }
                                        Text(
                                            if (sampleGate) "PAPER EVIDENCE FLOOR: PASSED · STILL NOT LIVE-TRADING APPROVAL"
                                            else "PAPER EVIDENCE FLOOR: NOT MET · " + evidenceGate.unmetReasons.take(3).joinToString(" · "),
                                            color = if (sampleGate) Green else Color(0xFFFFD58A),
                                            fontSize = 10.sp, fontWeight = FontWeight.Bold
                                        )
                                        Text("The 95% Wilson bound assumes independent trades; clustered market outcomes can overstate certainty. Clean chronological out-of-sample replay, regime checks and intratrade drawdown are still required. Liquidation, partial-fill and full depth impact are not modelled. Real order placement is disabled.", color = Color(0xFFFFD58A), fontSize = 9.sp)
                                    }
                                }
                                item { PremiumCard("FIVE POSITION SLOTS", "Maximum five simultaneous virtual positions") {
                                    (1..5).forEach { slot ->
                                        val p = engine.positions.firstOrNull { it.slot == slot }
                                        Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                                            Text("%02d".format(slot), color = Gold, fontWeight = FontWeight.Bold, modifier = Modifier.width(30.dp))
                                            Column(Modifier.weight(1f)) { Text(p?.symbol ?: "Available", color = Color.White, fontWeight = FontWeight.SemiBold); Text(if (p == null) "Waiting for qualified setup" else "${p.side} · Entry ${price(p.entry)}", color = Muted, fontSize = 9.sp) }
                                            if (p != null) Text(usd(markPosition(p)), color = if (markPosition(p) >= 0) Green else Red, fontSize = 11.sp)
                                        }
                                        if (slot < 5) HorizontalDivider(color = Panel2)
                                    }
                                } }
                                item { PremiumCard("OPEN POSITIONS", "Paper positions only") {
                                    if (engine.positions.isEmpty()) Text("No open simulated positions.", color = Muted, fontSize = 11.sp)
                                    engine.positions.forEach { p ->
                                        Row(verticalAlignment = Alignment.CenterVertically) { Column(Modifier.weight(1f)) { Text("${p.symbol} · ${p.side}", color = Color.White, fontWeight = FontWeight.Bold); Text("Entry ${price(p.entry)} · Last ${price(p.lastPrice)} · ${p.timeframeMinutes}m source · ETA ${"%.1f".format(p.estimatedMinutesToTarget)}m", color = Muted, fontSize = 10.sp) }; Text(usd(markPosition(p)), color = if (markPosition(p) >= 0) Green else Red) }
                                        Text("Notional ${usd(p.exposureUsdt)} · Funding ${usd(p.fundingPnlUsdt)} · Stop ${price(p.stop)} · Target ${price(p.target)} · Risk ${usd(p.riskUsdt)}", color = Muted, fontSize = 9.sp)
                                        TextButton(onClick = { engine.close(p) }) { Text("Close paper position", color = Gold) }
                                        HorizontalDivider(color = Panel2)
                                    }
                                } }
                                item { PremiumCard("TRADE HISTORY", "Completed virtual trades") {
                                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { TextButton(onClick = { showHistory = !showHistory }) { Text(if (showHistory) "Hide history" else "Show history") }; TextButton(onClick = { engine.reset() }) { Text("Reset wallet") } }
                                    if (showHistory) engine.history.take(50).forEach { t -> Row(Modifier.fillMaxWidth().padding(vertical = 5.dp), verticalAlignment = Alignment.CenterVertically) { Column(Modifier.weight(1f)) { Text("${t.symbol} · ${t.side}", color = Color.White, fontSize = 11.sp); Text("${t.timeframeMinutes}m source · ETA ${"%.1f".format(t.estimatedMinutesToTarget)}m · actual hold ${"%.1f".format(((t.closedAt-t.openedAt).coerceAtLeast(0L))/60_000.0)}m · ${t.reason}", color = Muted, fontSize = 9.sp) }; Text(usd(t.pnl), color = if (t.pnl >= 0) Green else Red, fontWeight = FontWeight.Bold) } }
                                } }
                            }
                            3 -> {
                                item { PageHeading("Technical Lab", "Adaptive short-term movement engine") }
                                item { PremiumCard("TECHNICAL-ONLY MODE", "No ML dependency or model-generated direction") {
                                    Text("Completed 1m/5m triggers plus independent breakout-retest, trend-continuation, sweep-reclaim, failed-breakout and live-flow absorption setups. 15m/1h structure, BTC/ETH relative strength, global long/short accounts, taker positioning, OI, funding, market regime, depth and observed liquidation skew refine ranking softly.", color = Green, fontSize = 12.sp)
                                    Text("Economic-event policy is implemented but no live calendar provider is connected yet. News/social/on-chain remain test-only until they show out-of-sample value.", color = Muted, fontSize = 9.sp)
                                    Text("EMA 8/21 · RSI7 slope · MACD · RVOL · VWAP · ATR/ADX/DMI · candle structure · live bid/ask and wrong-way checks.", color = Muted, fontSize = 10.sp)
                                    Spacer(Modifier.height(8.dp))
                                    Text("5m uses ATR-scaled impulse plus confirmed three-bar continuation; 1m triggers must align with the completed 5m trend. The technical score is not a calibrated win probability. Every accepted target must clear at least 0.40% net after fees and estimated slippage; a setup with insufficient structural room is rejected. The paper engine arms this profit floor on first touch, permits extension up to 0.70% net when supported, and exits on a retracement to +0.40% or at the 15-minute maximum holding time. Structure, 1.30 net R:R and wrong-way checks remain active.", color = Color(0xFFFFD58A), fontSize = 10.sp)
                                } }
                                item { SignalPanel(signals) }
                            }
                            else -> {
                                item { PageHeading("Settings", "Execution controls and app status") }
                                item { PremiumCard("EXECUTION SAFETY", "Virtual mode only · real orders disabled") {
                                    Text("Current mode: $mode", color = Color.White, fontSize = 12.sp)
                                    Text("Real account connection and real order placement are not implemented.", color = Muted, fontSize = 10.sp)
                                } }
                                item { PremiumCard("MANUAL LIVE SIZE PREVIEW · ₹12,000", "Separate from the $350,000 paper wallet · no orders are sent") {
                                    Text("No fixed rupee stop-risk or aggregate-risk cap. Quantity preview uses available account margin and 5x maximum leverage; the structural stop-loss amount is displayed, not capped. Manual order only.", color = Muted, fontSize = 10.sp)
                                    OutlinedTextField(
                                        value = usdtInrRateText,
                                        onValueChange = {
                                            usdtInrRateText = it
                                            manualSizingPrefs.edit().putString("usdt_inr", it).apply()
                                        },
                                        modifier = Modifier.fillMaxWidth(),
                                        singleLine = true,
                                        label = { Text("Current USDT → INR conversion") },
                                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal)
                                    )
                                    OutlinedTextField(
                                        value = activeLiveMarginInrText,
                                        onValueChange = {
                                            activeLiveMarginInrText = it
                                            manualSizingPrefs.edit().putString("active_margin_inr", it).apply()
                                        },
                                        modifier = Modifier.fillMaxWidth(),
                                        singleLine = true,
                                        label = { Text("Margin already used on Binance (₹)") },
                                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal)
                                    )
                                    OutlinedTextField(
                                        value = aggregateLiveRiskInrText,
                                        onValueChange = {
                                            aggregateLiveRiskInrText = it
                                            manualSizingPrefs.edit().putString("aggregate_risk_inr", it).apply()
                                        },
                                        modifier = Modifier.fillMaxWidth(),
                                        singleLine = true,
                                        label = { Text("Existing open stop-risk (₹, optional reference only)") },
                                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal)
                                    )
                                    val candidate = signals.firstOrNull()
                                    val fx = usdtInrRateText.toDoubleOrNull()
                                    val activeMargin = activeLiveMarginInrText.toDoubleOrNull()
                                    val openRisk = aggregateLiveRiskInrText.toDoubleOrNull() ?: 0.0
                                    when {
                                        candidate == null -> Text("No verified signal available; position size is not calculated.", color = Color(0xFFFFD58A), fontSize = 10.sp)
                                        fx == null || fx <= 0.0 -> Text("Enter a fresh USDT/INR conversion rate to calculate live quantity.", color = Color(0xFFFFD58A), fontSize = 10.sp)
                                        activeMargin == null || activeMargin < 0.0 ->
                                            Text("Enter valid existing margin.", color = Color(0xFFFFD58A), fontSize = 10.sp)
                                        else -> {
                                            val decision = ManualLiveSizingPolicy.calculate(
                                                ManualLiveSizingInput(
                                                    accountEquityInr = ManualLiveSizingPolicy.DEFAULT_EQUITY_INR,
                                                    activeMarginInr = activeMargin,
                                                    aggregateOpenRiskInr = openRisk,
                                                    usdtInr = fx,
                                                    entryPriceUsdt = candidate.entry,
                                                    stopPriceUsdt = candidate.stop,
                                                    side = candidate.side,
                                                    leverage = ManualLiveSizingPolicy.DEFAULT_MAX_LEVERAGE
                                                )
                                            )
                                            if (decision.result == null) {
                                                Text("Sizing blocked · ${decision.rejectionReason}", color = Color(0xFFFFD58A), fontSize = 10.sp)
                                            } else {
                                                val size = decision.result
                                                Text("Top verified setup · ${candidate.symbol} · ${candidate.side}", color = Green, fontWeight = FontWeight.Bold, fontSize = 11.sp)
                                                Text("Est. quantity ${"%.6f".format(size.quantityBase)} · Notional ${"%.2f".format(size.notionalUsdt)} USDT", color = Color.White, fontSize = 11.sp)
                                                Text("Required margin ₹${"%.0f".format(size.marginRequiredInr)} · Estimated loss at structural SL ₹${"%.0f".format(size.estimatedStopRiskInr)} · stop-risk ${"%.3f".format(size.effectiveStopRiskPctOfNotional)}% of notional", color = Muted, fontSize = 10.sp)
                                                Text("Uses 0.0375% fee each side (0.075% round trip) and estimated stop-exit slippage. Round quantity DOWN to Binance symbol step size. Funding, sudden gaps and liquidation are not guaranteed by this estimate; check Binance's current contract filters before manual order entry.", color = Color(0xFFFFD58A), fontSize = 9.sp)
                                            }
                                        }
                                    }
                                } }
                                item { PremiumCard("RISK CONTROLS", "USDⓈ-M perpetual paper simulation · mark-price valuation · no live orders") {
                                    Text("Maximum positions: $MAX_OPEN_POSITIONS · $50,000 notional cap per position", color = Muted, fontSize = 11.sp)
                                    Text("Protective stop uses Futures mark price · 0.5% per-trade risk ceiling · 2% aggregate open-risk ceiling. Binance funding settlements are included when confirmed from exchange history; an unresolved payment blocks the evidence gate.", color = Muted, fontSize = 10.sp)
                                } }
                                item { PremiumCard("CONNECTION & SCANNER", "Runtime diagnostics") {
                                    Text("USDⓈ-M API: $apiStatus", color = Color.White, fontSize = 11.sp)
                                    Text(fundingStatus, color = if (fundingStatus.contains("pending", true)) Color(0xFFFFD58A) else Muted, fontSize = 10.sp)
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
        Row(horizontalArrangement = Arrangement.spacedBy(2.dp)) { listOf("3m", "5m", "15m", "1h", "4h", "1d").forEach { tf -> TextButton(onClick = { onInterval(tf) }, contentPadding = PaddingValues(horizontal = 5.dp, vertical = 0.dp)) { Text(tf, color = if (interval == tf) Gold else Muted, fontSize = 10.sp) } } }
        CandleChart(candles)
        if (error.isNotBlank()) Text(error, color = Red, fontSize = 9.sp)
        Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) { listOf("BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT").forEach { sym -> OutlinedButton(onClick = { onSymbol(sym) }, contentPadding = PaddingValues(horizontal = 7.dp, vertical = 0.dp)) { Text(sym.removeSuffix("USDT"), fontSize = 9.sp) } } }
    }
}

@Composable
private fun SignalPanel(signals: List<Signal>) {
    PremiumCard("LIVE SIGNALS", "Fixed executable entry · +0.40% net floor · stretch target · structural stop") {
        if (signals.isEmpty()) {
            Text("No setup has passed the technical and live-price checks yet.", color = Muted, fontSize = 11.sp)
        }
        signals.take(20).forEach { signal ->
            val floorPrice = NetProfitPolicy.effectiveSlippageRate(signal.spreadPct)?.let { slip ->
                NetProfitPolicy.marketPriceForNetTarget(
                    signal.side, signal.entry, NetProfitPolicy.MIN_NET_PROFIT_PCT,
                    NetProfitPolicy.FEE_PER_SIDE_RATE, slip
                )
            }
            Column(Modifier.fillMaxWidth().padding(vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text("${signal.symbol} · ${signal.timeframeMinutes}m trigger", color = Color.White, fontWeight = FontWeight.Bold)
                        Text(signal.reason, color = Muted, fontSize = 9.sp, maxLines = 4)
                    }
                    Column(horizontalAlignment = Alignment.End) {
                        Text(signal.side, color = if (signal.side == "LONG") Green else Color(0xFFFF9C76), fontWeight = FontWeight.Bold)
                        Text("RANK ${"%.1f".format(signal.rankingScore)} · TECH SCORE ${signal.score.toInt()}/98", color = Gold, fontSize = 10.sp)
                        Text("Not a win probability", color = Muted, fontSize = 7.sp)
                    }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Column(Modifier.weight(1f)) {
                        Text("FIXED ENTRY", color = Gold, fontSize = 9.sp, fontWeight = FontWeight.Bold)
                        Text(price(signal.entry), color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                    }
                    Column(Modifier.weight(1f)) {
                        Text("ANALYSIS TARGET · ${"%.2f".format(signal.targetGrossPct)}% GROSS", color = Green, fontSize = 9.sp)
                        Text(price(signal.target), color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                    }
                    Column(Modifier.weight(1f)) {
                        Text("STRUCTURAL STOP", color = Red, fontSize = 9.sp)
                        Text(price(signal.stop), color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                    }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    Text("Estimated net after fees/slippage", color = Muted, fontSize = 9.sp)
                    Text("${"%.3f".format(signal.targetNetPct)}%", color = Green, fontSize = 10.sp, fontWeight = FontWeight.SemiBold)
                }
                Text(
                    "Profit floor +0.40% net at ${floorPrice?.let { price(it) } ?: "unavailable"} · stretch target +${"%.3f".format(signal.targetNetPct)}% net · paper floor locks after first touch and exits on retrace; max paper hold 15m.",
                    color = Gold, fontSize = 8.sp
                )
                Text(
                    "Estimated target time ${"%.1f".format(signal.estimatedMinutesToTarget)} min · ${signal.speedLabel} · expected move ${"%.3f".format(signal.expectedMovePerMinutePct)}%/min",
                    color = Gold, fontSize = 9.sp
                )
                Text(
                    "Mark ${price(signal.markPrice)} · funding ${"%.4f".format(signal.fundingRate * 100.0)}% · spread ${"%.3f".format(signal.spreadPct)}% · stop distance ${"%.2f".format(signal.stopPct)}%",
                    color = Muted, fontSize = 8.sp
                )
                Text(
                    "Entry is the verified executable quote. No alternate dip/confirmation entry. Target follows movement capacity and nearby swing structure.",
                    color = Muted, fontSize = 8.sp
                )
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
private fun usd(n:Double):String = "$"+DecimalFormat("#,##0.00").format(n)
private fun price(n:Double):String = DecimalFormat("0.########").format(n)
private fun markPosition(p:PaperPosition):Double {
    val netPct = NetProfitPolicy.netReturnPct(p.side, p.entry, p.lastPrice, p.feeRate, p.slipRate) ?: return 0.0
    return p.exposureUsdt * netPct / 100.0 + p.fundingPnlUsdt
}
