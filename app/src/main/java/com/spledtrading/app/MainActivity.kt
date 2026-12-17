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
private const val MAX_LEVERAGE = 5.0
private const val MAX_OPEN_POSITIONS = 5
private const val MAX_MANUAL_SIGNAL_SLOTS = 10
private const val MAX_MARK_PRICE_STREAMS = MAX_OPEN_POSITIONS + MAX_MANUAL_SIGNAL_SLOTS + 1
private const val MAX_SINGLE_TRADE_RISK_FRACTION = 0.005
private const val MAX_AGGREGATE_RISK_FRACTION = 0.02

data class OhlcCandle(
    val open: Double, val high: Double, val low: Double, val close: Double, val volume: Double,
    val takerBuyVolume: Double? = null
)
data class Signal(
    val symbol: String, val side: String, val score: Double,
    /** Original 3m technical score before context-only ranking adjustments. */
    val baseScore: Double = score,
    /** Single fixed executable entry, including current bid/ask and residual slippage. */
    val entry: Double,
    val target: Double,
    val stop: Double,
    val stopPct: Double,
    val targetGrossPct: Double,
    /** Estimated gross movement capacity used only to rank faster target opportunities. */
    val expectedGrossMovePct: Double = targetGrossPct,
    val reason: String,
    val sourceCandleCloseTimeMs: Long = 0L,
    val markPrice: Double = entry,
    val indexPrice: Double = entry,
    val fundingRate: Double = 0.0,
    val nextFundingTimeMs: Long = 0L,
    val spreadPct: Double = 0.0,
    val targetNetPct: Double = NetProfitPolicy.MIN_NET_PROFIT_PCT,
    val quantityStepSize: Double = 0.0,
    val minQuantity: Double = 0.0
)
data class PaperPosition(
    val id: String, val slot: Int, val symbol: String, val side: String,
    val entry: Double, val qty: Double, val exposureInr: Double, val collateralInr: Double,
    val riskInr: Double, val stop: Double, val target: Double, val openedAt: Long,
    val entryCost: Double, val feeRate: Double, val slipRate: Double,
    var lastPrice: Double, var peakPrice: Double, var targetReached: Boolean = false,
    val fundingRate: Double = 0.0,
    val nextFundingTimeMs: Long = 0L,
    val fundingPnlInr: Double = 0.0,
    val lastFundingAppliedAtMs: Long = 0L
)
data class ClosedTrade(
    val symbol: String, val side: String, val entry: Double, val exit: Double,
    val pnl: Double, val reason: String, val closedAt: Long,
    /** Opening timestamp and notional are required for version-scoped validation metrics. */
    val openedAt: Long = 0L,
    val notionalInr: Double = 0.0
)
data class FuturesPremium(
    val markPrice: Double,
    val indexPrice: Double,
    val fundingRate: Double,
    val nextFundingTimeMs: Long,
    val updatedAt: Long
)
private data class LiveTickerPrice(val price: Double, val updatedAtMs: Long)
data class ScanResult(
    val signals: List<Signal>, val prices: Map<String, Double>,
    val discovered: Int, val analysed: Int, val rejectionReasons: Map<String, Int>,
    val futuresPremiums: Map<String, FuturesPremium> = emptyMap()
)
private object BinancePublic {
    private class BinanceRateLimitException(code: Int, body: String) :
        IllegalStateException("Binance rate limited the scanner (HTTP $code). Back off before retrying. $body")

    private val scanMutex = Mutex()
    // 2.9.3 audit: inspect the complete ranked universe while keeping Binance request pressure bounded.
    private const val MAX_DEEP_ANALYSIS_SYMBOLS = 600
    private const val MAX_CONCURRENT_SYMBOL_ANALYSIS = 8
    private const val MAX_ONE_MINUTE_CONFIRMATION_SYMBOLS = 30
    private const val MAX_CONCURRENT_ONE_MINUTE_CONFIRMATION = 4
    private const val MAX_ADVANCED_CONTEXT_SYMBOLS = 40
    private const val MAX_CONCURRENT_ADVANCED_CONTEXT = 4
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
        val orderBook: OrderBookNotional?
    )
    private val openInterestSnapshots = ConcurrentHashMap<String, OpenInterestObservation>()
    @Volatile private var currentUsdtInrRate = UsdtInrRatePolicy.FALLBACK_RATE
    @Volatile private var lastFxRateRefreshAtMs = 0L
    private const val FX_RATE_REFRESH_INTERVAL_MS = 24L * 60L * 60L * 1000L

    fun usdtInrRate(): Double = currentUsdtInrRate

    private fun refreshUsdtInrRateIfNeeded() {
        val now = System.currentTimeMillis()
        if (lastFxRateRefreshAtMs > 0L && now >= lastFxRateRefreshAtMs &&
            now - lastFxRateRefreshAtMs < FX_RATE_REFRESH_INTERVAL_MS
        ) return
        val rate = runCatching {
            val request = Request.Builder()
                .url("https://open.er-api.com/v6/latest/USD")
                .header("User-Agent", "SPLED-TRADING-Paper/2.9.14")
                .get().build()
            restClient.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return@use null
                val payload = JSONObject(response.body?.string().orEmpty())
                val value = payload.optJSONObject("rates")?.optDouble("INR", Double.NaN) ?: Double.NaN
                value.takeIf { payload.optString("result") == "success" && UsdtInrRatePolicy.isValid(it) }
            }
        }.getOrNull()
        if (rate != null) currentUsdtInrRate = rate
        lastFxRateRefreshAtMs = if (rate != null) now else now - FX_RATE_REFRESH_INTERVAL_MS + 60L * 60L * 1000L
    }

    // Exchange candle/mark timestamps are compared against Binance server time,
    // not the handset wall clock. Re-sync periodically to limit clock drift.
    @Volatile private var exchangeClockOffsetMs: Long = 0L
    @Volatile private var exchangeClockSyncedAtLocalMs: Long = 0L
    private const val MAX_EXCHANGE_CLOCK_SYNC_AGE_MS = 5L * 60L * 1000L

    private fun exchangeNowMs(): Long = System.currentTimeMillis() + exchangeClockOffsetMs
    fun currentExchangeTimeMs(): Long = exchangeNowMs()

    private fun syncExchangeClockIfNeeded() {
        val localNow = System.currentTimeMillis()
        if (exchangeClockSyncedAtLocalMs > 0L &&
            localNow >= exchangeClockSyncedAtLocalMs &&
            localNow - exchangeClockSyncedAtLocalMs < MAX_EXCHANGE_CLOCK_SYNC_AGE_MS
        ) return

        val requestStartedAtMs = System.currentTimeMillis()
        val serverTimeMs = JSONObject(get("/fapi/v1/time")).optLong("serverTime", 0L)
        val requestFinishedAtMs = System.currentTimeMillis()
        val offset = ExchangeClockPolicy.offsetMs(
            serverTimeMs, requestStartedAtMs, requestFinishedAtMs
        ) ?: throw IllegalStateException("Binance server clock could not be synchronised safely")
        exchangeClockOffsetMs = offset
        exchangeClockSyncedAtLocalMs = requestFinishedAtMs
    }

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

    fun connectTickerStream(
        symbols: List<String>,
        onPrice: (String, Double) -> Unit,
        onMarkData: (String, FuturesPremium) -> Unit,
        onState: (String) -> Unit
    ): WebSocket? {
        val eligible = symbols.distinct().take(250)
        val tickerStreams = eligible.map { it.lowercase(Locale.US) + "@ticker" }
        // Contract last price is tracked for the scanner universe. Mark streams cover
        // five paper positions, the chart symbol and the ten displayed manual signals.
        val markStreams = eligible.take(MAX_MARK_PRICE_STREAMS)
            .map { it.lowercase(Locale.US) + "@markPrice@1s" }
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
                            onMarkData(symbol, FuturesPremium(mark, index, funding, nextFunding, System.currentTimeMillis()))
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

    /** Single-symbol mark/index/funding refresh used when that position's mark stream stalls. */
    suspend fun fetchPremiumIndex(symbol: String): FuturesPremium? = withContext(Dispatchers.IO) {
        require(symbol.matches(Regex("^[A-Z0-9_]+$"))) { "Invalid symbol" }
        val row = JSONObject(get("/fapi/v1/premiumIndex?symbol=$symbol"))
        val mark = row.optString("markPrice").toDoubleOrNull() ?: return@withContext null
        val index = row.optString("indexPrice").toDoubleOrNull() ?: return@withContext null
        val funding = row.optString("lastFundingRate").toDoubleOrNull() ?: return@withContext null
        val nextFunding = row.optLong("nextFundingTime", 0L)
        if (mark <= 0.0 || index <= 0.0 || !funding.isFinite() || nextFunding <= 0L) return@withContext null
        FuturesPremium(mark, index, funding, nextFunding, System.currentTimeMillis())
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
                    // updatedAt is a local receipt timestamp; exchange event time is
                    // not comparable with the handset clock used by freshness checks.
                    put(symbol, FuturesPremium(mark, index, funding, nextFunding, System.currentTimeMillis()))
                }
            }
        }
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

    suspend fun fetchClosedCandles(symbol: String, interval: String, limit: Int = 30): List<OhlcCandle> =
        withContext(Dispatchers.IO) {
            require(symbol.matches(Regex("^[A-Z0-9_]+$"))) { "Invalid symbol" }
            require(interval == "1m" || interval == "3m" || interval == "15m" || interval == "1h") {
                "Unsupported candle interval"
            }
            require(limit in 6..150) { "Invalid candle limit" }
            val raw = JSONArray(get("/fapi/v1/klines?symbol=$symbol&interval=$interval&limit=$limit"))
            parseCandles(closedCandles(raw))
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

    private fun fetchAdvancedMarketSnapshot(symbol: String): AdvancedMarketSnapshot {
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

        val now = exchangeNowMs()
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
        return AdvancedMarketSnapshot(
            fifteenMinuteBars = fifteenMinuteBars,
            oneHourBars = oneHourBars,
            openInterestChangePct = openInterestChangePct,
            orderBook = orderBook
        )
    }

    suspend fun scan(
        onUniverseReady: (Map<String, Double>) -> Unit = {},
        onProgress: (completed: Int, total: Int) -> Unit = { _, _ -> }
    ): ScanResult = withContext(Dispatchers.IO) {
        scanMutex.withLock {
        syncExchangeClockIfNeeded()
        refreshUsdtInrRateIfNeeded()
        val info = JSONObject(get("/fapi/v1/exchangeInfo")).getJSONArray("symbols")
        val tickers = JSONArray(get("/fapi/v1/ticker/24hr"))
        val books = JSONArray(get("/fapi/v1/ticker/bookTicker"))
        val allowed = HashSet<String>()
        val quantityFilters = mutableMapOf<String, Pair<Double, Double>>()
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
                var lotSize: Pair<Double, Double>? = null
                var marketLotSize: Pair<Double, Double>? = null
                if (filters != null) {
                    for (filterIndex in 0 until filters.length()) {
                        val filter = filters.optJSONObject(filterIndex) ?: continue
                        val type = filter.optString("filterType")
                        if (type != "LOT_SIZE" && type != "MARKET_LOT_SIZE") continue
                        val step = filter.optString("stepSize").toDoubleOrNull() ?: continue
                        val minimum = filter.optString("minQty").toDoubleOrNull() ?: continue
                        if (!step.isFinite() || step <= 0.0 || !minimum.isFinite() || minimum < 0.0) continue
                        if (type == "MARKET_LOT_SIZE") marketLotSize = step to minimum else lotSize = step to minimum
                    }
                }
                (marketLotSize ?: lotSize)?.let { quantityFilters[symbol] = it }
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
                updatedAtMs = row.optLong("time", exchangeNowMs())
            )
            if (symbol.isNotBlank() && quote.spreadPct() != null) {
                bookQuotes[symbol] = quote
            }
        }

        val ranked = (0 until tickers.length()).map { tickers.getJSONObject(it) }
            .filter { it.optString("symbol") in allowed && it.optDouble("quoteVolume") >= 1_000_000.0 }
            .sortedByDescending {
                val lastPrice = it.optDouble("lastPrice")
                val dailyMove = kotlin.math.abs(it.optDouble("priceChangePercent")).coerceIn(0.0, 60.0)
                val dailyRange = if (lastPrice > 0.0)
                    ((it.optDouble("highPrice") - it.optDouble("lowPrice")) / lastPrice * 100.0).coerceIn(0.0, 60.0)
                    else 0.0
                val turnover = kotlin.math.ln1p(it.optDouble("quoteVolume").coerceAtLeast(0.0))
                dailyMove * 0.45 + dailyRange * 0.35 + turnover * 0.20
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
        val scanTotal = minOf(ranked.size, MAX_DEEP_ANALYSIS_SYMBOLS)
        onProgress(0, scanTotal)
        val rateLimited = AtomicBoolean(false)
        val completed = AtomicInteger(0)
        val outcomes = coroutineScope {
            val gate = Semaphore(permits = MAX_CONCURRENT_SYMBOL_ANALYSIS)
            ranked.take(MAX_DEEP_ANALYSIS_SYMBOLS).map { ticker ->
                async {
                    val outcome = gate.withPermit {
                        if (rateLimited.get()) {
                            return@withPermit SymbolScanOutcome(null, false, "Binance rate limit · scan paused")
                        }
                        val symbol = ticker.optString("symbol")
                        try {
                            val bars = closedCandles(JSONArray(
                                get("/fapi/v1/klines?symbol=$symbol&interval=${ShortTermMovementIntelligence.INPUT_INTERVAL}&limit=100")
                            ))
                            val analysed = bars.length() >= 30
                            val spread = bookQuotes[symbol]?.spreadPct() ?: Double.NaN
                            val candles = parseCandles(bars)
                            val signal = buildShortTermSignal(symbol, bars, spread)
                            SymbolScanOutcome(
                                signal = signal,
                                analysed = analysed,
                                rejection = if (signal == null) "No short-term momentum / gross-move / spread / structural-risk setup" else null,
                                candles = candles.takeIf { signal != null }
                            )
                        } catch (e: BinanceRateLimitException) {
                            rateLimited.set(true)
                            SymbolScanOutcome(null, false, "Binance rate limit · scan paused")
                        } catch (e: kotlinx.coroutines.CancellationException) {
                            throw e
                        } catch (e: Exception) {
                            SymbolScanOutcome(null, false, "Market data unavailable · ${e.javaClass.simpleName}")
                        }
                    }
                    onProgress(completed.incrementAndGet(), scanTotal)
                    outcome
                }
            }.awaitAll()
        }

        val analysedCount = outcomes.count { it.analysed }
        val candlesBySymbol = outcomes.mapNotNull { outcome ->
            val symbol = outcome.signal?.symbol ?: return@mapNotNull null
            outcome.candles?.let { symbol to it }
        }.toMap()
        for (outcome in outcomes) {
            outcome.rejection?.let { reason ->
                rejectionReasons[reason] = (rejectionReasons[reason] ?: 0) + 1
            }
            val signal = outcome.signal ?: continue
            val btcHeadwind = (btcRegime == "BULL" && signal.side == "SHORT") ||
                (btcRegime == "BEAR" && signal.side == "LONG")
            val btcTailwind = (btcRegime == "BULL" && signal.side == "LONG") ||
                (btcRegime == "BEAR" && signal.side == "SHORT")
            val adjustedScore = (signal.score + (if (btcTailwind) 2.0 else 0.0) -
                (if (btcHeadwind) 3.0 else 0.0)).coerceIn(0.0, 98.0)
            signals.add(signal.copy(
                score = adjustedScore,
                reason = signal.reason + " · BTC 3m $btcRegime" +
                    if (btcHeadwind) " (counter-trend)" else ""
            ))
        }

        // Add independent higher-timeframe / structure / flow / OI / depth context to a
        // bounded shortlist. All of these are soft ranking inputs; unavailable data keeps
        // the original 3m candidate intact, so the added intelligence cannot create a
        // new hard gate or hide valid opportunities.
        // A closed 3m signal is only a setup hypothesis. Verify the immediate
        // 1m micro-trend independently before it can reach the executable shortlist.
        val rawPreliminaryCandidates = FastTargetPriorityPolicy.rank(signals)
        val oneMinuteShortlist = rawPreliminaryCandidates.take(MAX_ONE_MINUTE_CONFIRMATION_SYMBOLS)
        val oneMinuteChecks = coroutineScope {
            val gate = Semaphore(permits = MAX_CONCURRENT_ONE_MINUTE_CONFIRMATION)
            oneMinuteShortlist.map { signal ->
                async(Dispatchers.IO) {
                    gate.withPermit {
                        try {
                            val oneMinuteBars = fetchClosedCandles(signal.symbol, "1m", 30)
                            signal.symbol to ShortHorizonConfirmationPolicy.assess(signal.side, oneMinuteBars)
                        } catch (e: BinanceRateLimitException) {
                            rateLimited.set(true)
                            signal.symbol to ShortHorizonConfirmation(false, "Binance rate limit during 1m confirmation", 0.0, 0.0)
                        } catch (e: kotlinx.coroutines.CancellationException) {
                            throw e
                        } catch (_: Exception) {
                            signal.symbol to ShortHorizonConfirmation(false, "1m confirmation data unavailable", 0.0, 0.0)
                        }
                    }
                }
            }.awaitAll()
        }.toMap()
        val preliminaryCandidates = oneMinuteShortlist.filter { signal ->
            val check = oneMinuteChecks[signal.symbol]
            if (check?.accepted != true) {
                val reason = check?.reason ?: "1m confirmation unavailable"
                rejectionReasons["1m veto · $reason"] = (rejectionReasons["1m veto · $reason"] ?: 0) + 1
                false
            } else {
                val targetEtaMinutes = ShortHorizonConfirmationPolicy.estimateMinutesToTarget(
                    signal.targetGrossPct, check.signedMomentumPct
                )
                if (targetEtaMinutes == null ||
                    targetEtaMinutes > ShortHorizonConfirmationPolicy.MAX_ESTIMATED_TARGET_MINUTES
                ) {
                    rejectionReasons["1m veto · estimated target ETA exceeds 12m"] =
                        (rejectionReasons["1m veto · estimated target ETA exceeds 12m"] ?: 0) + 1
                    false
                } else {
                    val index = signals.indexOfFirst { it.symbol == signal.symbol }
                    val checkReason = check.reason +
                        " · conservative target ETA %.1f min".format(targetEtaMinutes)
                    if (index >= 0) signals[index] = signal.copy(reason = signal.reason + " · " + checkReason)
                    true
                }
            }
        }
        if (rawPreliminaryCandidates.size > oneMinuteShortlist.size) {
            rejectionReasons["Beyond bounded 1m confirmation shortlist"] =
                rawPreliminaryCandidates.size - oneMinuteShortlist.size
        }
        val contextCandidates = preliminaryCandidates.take(MAX_ADVANCED_CONTEXT_SYMBOLS)
        val contextSignals = coroutineScope {
            val gate = Semaphore(permits = MAX_CONCURRENT_ADVANCED_CONTEXT)
            contextCandidates.map { signal ->
                async(Dispatchers.IO) {
                    gate.withPermit {
                        if (rateLimited.get()) return@withPermit signal
                        val sourceBars = candlesBySymbol[signal.symbol].orEmpty()
                        if (sourceBars.size < 30) return@withPermit signal
                        try {
                            val snapshot = fetchAdvancedMarketSnapshot(signal.symbol)
                            val context = AdvancedMarketIntelligence.evaluate(
                                side = signal.side,
                                threeMinuteBars = sourceBars,
                                fifteenMinuteBars = snapshot.fifteenMinuteBars,
                                oneHourBars = snapshot.oneHourBars,
                                btcThreeMinuteBars = btcCandles,
                                openInterestChangePct = snapshot.openInterestChangePct,
                                orderBook = snapshot.orderBook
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
        val candidates = FastTargetPriorityPolicy.rank(
            preliminaryCandidates.map { enrichedBySymbol[it.symbol] ?: it }
        )
        // Verify every preliminary candidate; the old top-20 cap hid lower-ranked valid setups.
        val livePrices = if (candidates.isEmpty()) emptyMap() else
            runCatching { fetchPrices(candidates.map { it.symbol }) }.getOrDefault(emptyMap())
        val allPremiums = runCatching { fetchPremiumIndex() }.getOrDefault(emptyMap())
        // Take the executable quote snapshot last so it stays fresh through all candidate checks.
        val quoteSnapshotTime = exchangeNowMs()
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
        val now = exchangeNowMs()
        val verified = mutableListOf<Signal>()
        for (signal in candidates) {
            val livePrice = livePrices[signal.symbol]
            val premium = allPremiums[signal.symbol]
            // A Futures mark/index snapshot is mandatory. Last-trade price is not
            // a substitute for mark price in USD-M position validation.
            val markPrice = premium?.markPrice
            val bookQuote = freshBookQuotes[signal.symbol] ?: bookQuotes[signal.symbol]
            val entryQuote = bookQuote?.entryQuotePrice(signal.side)
            val localQuoteNow = System.currentTimeMillis()
            val premiumFresh = premium != null &&
                LiveMarketDataFreshnessPolicy.isFresh(premium.updatedAt, localQuoteNow, 10_000L)
            val directionIntact = livePrice != null && markPrice != null && entryQuote != null &&
                WrongWayTradeGuard.liveDirectionIntact(signal.side, signal.entry, livePrice, markPrice, entryQuote)
            val basicAccepted = livePrice != null && markPrice != null &&
                bookQuote != null && bookQuote.isFresh(now) && entryQuote != null && premiumFresh &&
                SignalFreshnessPolicy.isFresh(signal.sourceCandleCloseTimeMs, now) &&
                SignalFreshnessPolicy.isEntryDriftAcceptable(signal.entry, livePrice) &&
                SignalFreshnessPolicy.isEntryDriftAcceptable(signal.entry, entryQuote) &&
                SignalFreshnessPolicy.isPriceInsidePlan(signal.side, livePrice, signal.stop, signal.target) &&
                SignalFreshnessPolicy.isPriceInsidePlan(signal.side, markPrice, signal.stop, signal.target) &&
                directionIntact
            if (!basicAccepted) {
                val rejection = when {
                    bookQuote == null || !bookQuote.isFresh(now) -> "Missing or stale executable bid/ask"
                    premium != null && !premiumFresh -> "Stale Futures mark data"
                    !directionIntact -> "Wrong-way live quote reversal"
                    else -> "Signal aged, price drifted, or target already passed"
                }
                rejectionReasons[rejection] = (rejectionReasons[rejection] ?: 0) + 1
                continue
            }
            val live = livePrice ?: continue
            val mark = markPrice ?: continue
            val quote = bookQuote ?: continue
            val verifiedSpread = quote.spreadPct() ?: continue
            val exitSlipRate = NetProfitPolicy.effectiveSlippageRate(verifiedSpread) ?: continue
            val entryFill = quote.estimatedEntryFillPrice(signal.side, NetProfitPolicy.BASE_SLIPPAGE_PER_SIDE_RATE) ?: continue
            val target = if (signal.side == "LONG")
                entryFill * (1.0 + signal.targetGrossPct / 100.0)
            else entryFill * (1.0 - signal.targetGrossPct / 100.0)
            val actualNetAtTarget = NetProfitPolicy.netReturnPct(
                signal.side, entryFill, target, NetProfitPolicy.FEE_PER_SIDE_RATE, exitSlipRate
            ) ?: continue
            if (actualNetAtTarget + 1e-9 < NetProfitPolicy.MIN_ACTIONABLE_NET_TARGET_PCT) {
                rejectionReasons["Verified net target below minimum after fees and slippage"] =
                    (rejectionReasons["Verified net target below minimum after fees and slippage"] ?: 0) + 1
                continue
            }
            val stopPct = abs(entryFill - signal.stop) / entryFill * 100.0
            val stopOnCorrectSide = if (signal.side == "LONG") signal.stop < entryFill else signal.stop > entryFill
            val stopExitFill = if (signal.side == "LONG") signal.stop * (1.0 - exitSlipRate)
                else signal.stop * (1.0 + exitSlipRate)
            val grossStopLossPct = if (signal.side == "LONG") (entryFill - stopExitFill) / entryFill * 100.0
                else (stopExitFill - entryFill) / entryFill * 100.0
            val stopFeePct = (NetProfitPolicy.FEE_PER_SIDE_RATE +
                (stopExitFill / entryFill) * NetProfitPolicy.FEE_PER_SIDE_RATE) * 100.0
            val netStopRiskPct = grossStopLossPct + stopFeePct
            val netRewardRisk = if (netStopRiskPct > 0.0) actualNetAtTarget / netStopRiskPct else 0.0
            val finalPriceInsidePlan =
                SignalFreshnessPolicy.isPriceInsidePlan(signal.side, live, signal.stop, target) &&
                    SignalFreshnessPolicy.isPriceInsidePlan(signal.side, mark, signal.stop, target)
            if (!stopOnCorrectSide || !stopPct.isFinite() || stopPct !in 0.05..0.80 ||
                !netStopRiskPct.isFinite() || netStopRiskPct <= 0.0 || netStopRiskPct > 1.00 ||
                !netRewardRisk.isFinite() || netRewardRisk + 1e-9 < ShortTermMovementIntelligence.MIN_NET_REWARD_RISK ||
                !finalPriceInsidePlan) {
                rejectionReasons["Live structural stop or target invalid"] =
                    (rejectionReasons["Live structural stop or target invalid"] ?: 0) + 1
                continue
            }
            verified.add(signal.copy(
                entry = entryFill,
                target = target,
                targetNetPct = actualNetAtTarget,
                stopPct = stopPct,
                markPrice = mark,
                indexPrice = premium?.indexPrice ?: live,
                fundingRate = premium?.fundingRate ?: 0.0,
                nextFundingTimeMs = premium?.nextFundingTimeMs ?: 0L,
                spreadPct = verifiedSpread,
                quantityStepSize = quantityFilters[signal.symbol]?.first ?: 0.0,
                minQuantity = quantityFilters[signal.symbol]?.second ?: 0.0
            ))
            if (verified.size >= 10) break
        }
        prices.putAll(livePrices)
        val trackedSymbols = ranked.take(250).map { it.optString("symbol") }.toSet()
        val trackedPremiums = allPremiums.filterKeys { it in trackedSymbols }
        ScanResult(verified, prices, allowed.size, analysedCount, rejectionReasons, trackedPremiums)
        }
    }

    private fun closedCandles(raw: JSONArray): JSONArray {
        val out = JSONArray()
        val now = exchangeNowMs()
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
                    k.optDouble(9, Double.NaN).takeIf { it.isFinite() }
                )
            }.getOrNull()
        }

    private fun buildShortTermSignal(symbol: String, bars: JSONArray, spreadPct: Double): Signal? {
        if (bars.length() < 30) return null
        val candles = parseCandles(bars)
        val plan = ShortTermMovementIntelligence.analyze(candles, spreadPct) ?: return null
        val closeTime = bars.getJSONArray(bars.length() - 1).optLong(6, 0L)
        if (!SignalFreshnessPolicy.isCandleClosed(closeTime, exchangeNowMs())) return null
        return Signal(
            symbol = symbol,
            side = plan.side,
            score = plan.score,
            entry = plan.entry,
            target = plan.target,
            stop = plan.stop,
            stopPct = plan.stopPct,
            targetGrossPct = plan.targetGrossPct,
            expectedGrossMovePct = plan.expectedGrossMovePct,
            reason = plan.reason,
            sourceCandleCloseTimeMs = closeTime,
            spreadPct = plan.spreadPct,
            targetNetPct = plan.expectedNetPct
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

private class PaperEngine(context: Context) {
    private val prefs = context.getSharedPreferences("spled_paper_v1", Context.MODE_PRIVATE)

    init {
        migrateLegacyPaperLedger()
    }

    private fun migrateLegacyPaperLedger() {
        if (prefs.getInt("paper_units_version", 0) >= 2) return
        val fxRate = BinancePublic.usdtInrRate()
        val oldHistory = JSONArray(prefs.getString("history", "[]"))
        val convertedHistory = JSONArray()
        for (i in 0 until oldHistory.length()) {
            val old = oldHistory.optJSONObject(i) ?: continue
            val converted = JSONObject(old.toString())
            val oldPnl = old.optDouble("pnl", Double.NaN)
            if (oldPnl.isFinite()) converted.put("pnl", oldPnl * fxRate)
            val oldNotionalUsdt = old.optDouble("notionalUsdt", 0.0)
            val oldNotionalInr = old.optDouble("notionalInr", 0.0)
            val convertedNotional = when {
                oldNotionalInr.isFinite() && oldNotionalInr > 0.0 -> oldNotionalInr
                oldNotionalUsdt.isFinite() && oldNotionalUsdt > 0.0 -> oldNotionalUsdt * fxRate
                else -> 0.0
            }
            if (convertedNotional > 0.0) converted.put("notionalInr", convertedNotional)
            converted.remove("notionalUsdt")
            converted.put("reason", "Legacy paper result converted to INR · " + old.optString("reason"))
            convertedHistory.put(converted)
        }
        prefs.edit()
            .putString("positions", "[]")
            .putString("history", convertedHistory.toString())
            .putString("processed_signal_keys", "")
            .putInt("tradesToday", 0)
            .putInt("paper_units_version", 2)
            .putLong("forward_validation_started_at_2910_inr", System.currentTimeMillis())
            .apply()
    }

    private val validationStartedAtMs: Long = prefs.getLong("forward_validation_started_at_2910_inr", 0L)
        .takeIf { it > 0L } ?: System.currentTimeMillis().also {
            prefs.edit().putLong("forward_validation_started_at_2910_inr", it).apply()
        }

    fun forwardValidationStats(): ForwardValidationStats =
        ForwardValidationAnalyzer.calculate(history, validationStartedAtMs, START_CAPITAL)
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
            o.getDouble("last"),o.getDouble("peak"),o.optBoolean("targetReached"),
            o.optDouble("fundingRate", 0.0), o.optLong("nextFundingTime", 0L),
            o.optDouble("fundingPnlInr", 0.0), o.optLong("lastFundingApplied", 0L)) }
    }.getOrDefault(emptyList())

    private fun loadHistory(): List<ClosedTrade> = runCatching {
        val a = JSONArray(prefs.getString("history", "[]"))
        (0 until a.length()).map { val o = a.getJSONObject(it); ClosedTrade(
            o.getString("symbol"),o.getString("side"),o.getDouble("entry"),o.getDouble("exit"),
            o.getDouble("pnl"),o.getString("reason"),o.getLong("closed"),
            o.optLong("opened", 0L), o.optDouble("notionalInr", 0.0)) }
    }.getOrDefault(emptyList())

    @Synchronized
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
            .put("last",x.lastPrice).put("peak",x.peakPrice).put("targetReached",x.targetReached)
            .put("fundingRate",x.fundingRate).put("nextFundingTime",x.nextFundingTimeMs)
            .put("fundingPnlInr",x.fundingPnlInr).put("lastFundingApplied",x.lastFundingAppliedAtMs)) }
        val h = JSONArray()
        history.take(300).forEach { x -> h.put(JSONObject().put("symbol",x.symbol).put("side",x.side)
            .put("entry",x.entry).put("exit",x.exit).put("pnl",x.pnl).put("reason",x.reason)
            .put("closed",x.closedAt).put("opened",x.openedAt).put("notionalInr",x.notionalInr)) }
        prefs.edit().putString("positions",p.toString()).putString("history",h.toString())
            .putInt("tradesToday",tradesToday)
            .putString("processed_signal_keys", processedSignalKeys.toList().takeLast(2_000).joinToString("\n"))
            .apply()
    }

    @Synchronized
    fun updatePrices(prices: Map<String, Double>) {
        positions = positions.map { p -> p.copy(lastPrice = prices[p.symbol] ?: p.lastPrice) }
        manage()
        persist()
    }

    /** Applies any crossed funding settlement once, using the last rate known before settlement. */
    @Synchronized
    fun updatePremiums(premiums: Map<String, FuturesPremium>) {
        val now = BinancePublic.currentExchangeTimeMs()
        val fxRate = BinancePublic.usdtInrRate()
        positions = positions.map { p ->
            val premium = premiums[p.symbol]
            val markPrice = premium?.markPrice ?: p.lastPrice
            val due = FundingPaymentPolicy.isDue(p.nextFundingTimeMs, p.lastFundingAppliedAtMs, now)
            val fundingPayment = if (due) {
                val notionalInr = markPrice * p.qty * fxRate
                FundingPaymentPolicy.paymentInr(p.side, notionalInr, p.fundingRate) ?: 0.0
            } else 0.0
            p.copy(
                lastPrice = markPrice,
                fundingPnlInr = p.fundingPnlInr + fundingPayment,
                lastFundingAppliedAtMs = if (due) p.nextFundingTimeMs else p.lastFundingAppliedAtMs,
                fundingRate = premium?.fundingRate ?: p.fundingRate,
                nextFundingTimeMs = premium?.nextFundingTimeMs ?: p.nextFundingTimeMs
            )
        }
        manage()
        persist()
    }

    @Synchronized
    fun enter(signals: List<Signal>) {
        val used = positions.map { it.symbol }.toMutableSet()
        val current = positions.toMutableList()
        val aggregateRiskLimit = START_CAPITAL * MAX_AGGREGATE_RISK_FRACTION
        val singleTradeRiskLimit = START_CAPITAL * MAX_SINGLE_TRADE_RISK_FRACTION
        for (s in signals) {
            if (current.size >= MAX_OPEN_POSITIONS) break
            val signalKey = SignalFreshnessPolicy.signalKey(s.symbol, s.sourceCandleCloseTimeMs) ?: continue
            // Context adjustments only reorder the shortlist; they must not introduce
            // a new hard veto for a candidate that passed the unchanged base engine.
            if (signalKey in processedSignalKeys || s.baseScore < 60.0 || s.symbol in used) continue
            val slot = (1..MAX_OPEN_POSITIONS).firstOrNull { n -> current.none { it.slot == n } } ?: break
            val fee = NetProfitPolicy.FEE_PER_SIDE_RATE
            val slip = NetProfitPolicy.effectiveSlippageRate(s.spreadPct) ?: continue
            val exposure = SLOT_CAP
            val collateral = exposure / MAX_LEVERAGE
            val fxRate = BinancePublic.usdtInrRate()
            // Signal.entry is the single verified ask/bid entry including residual slippage.
            val entry = s.entry
            val target = NetProfitPolicy.marketPriceForNetTarget(
                s.side, entry, s.targetNetPct, fee, slip
            ) ?: continue
            val qty = exposure / (entry * fxRate)
            if (SignalFreshnessPolicy.riskAmount(entry, s.stop, s.side, qty) == null) continue
            val adverseStopFill = if (s.side == "LONG") s.stop * (1.0 - slip) else s.stop * (1.0 + slip)
            val lossDistance = if (s.side == "LONG") entry - adverseStopFill else adverseStopFill - entry
            if (!lossDistance.isFinite() || lossDistance <= 0.0) continue
            val stopExitFee = adverseStopFill * qty * fxRate * fee
            val risk = lossDistance * qty * fxRate + exposure * fee + stopExitFee
            if (!risk.isFinite() || risk > singleTradeRiskLimit) continue
            if (current.sumOf { it.riskInr } + risk > aggregateRiskLimit) continue
            current.add(PaperPosition(UUID.randomUUID().toString(),slot,s.symbol,s.side,entry,qty,exposure,
                collateral,risk,s.stop,target,System.currentTimeMillis(),exposure*fee,fee,slip,
                s.markPrice,s.markPrice,false,s.fundingRate,s.nextFundingTimeMs,0.0,0L))
            used.add(s.symbol)
            processedSignalKeys.add(signalKey)
            tradesToday++
        }
        positions = current
        persist()
    }

    private fun mark(p: PaperPosition): Double {
        val fxRate = BinancePublic.usdtInrRate()
        val estimatedExit = if (p.side == "LONG") p.lastPrice * (1.0 - p.slipRate)
            else p.lastPrice * (1.0 + p.slipRate)
        val gross = (if (p.side == "LONG") estimatedExit - p.entry else p.entry - estimatedExit) *
            p.qty * fxRate
        val exitNotionalInr = estimatedExit * p.qty * fxRate
        val exitFee = exitNotionalInr * p.feeRate
        return gross - p.entryCost - exitFee + p.fundingPnlInr
    }

    /** Clock watchdog: evaluates timeout exits even when no WebSocket tick arrives. */
    @Synchronized
    fun checkExitClock() {
        val beforePositions = positions
        val beforeHistory = history
        manage()
        if (positions != beforePositions || history != beforeHistory) persist()
    }

    private fun manage() {
        val fxRate = BinancePublic.usdtInrRate()
        val survivors = mutableListOf<PaperPosition>()
        val closed = mutableListOf<ClosedTrade>()
        for (p in positions) {
            val peak = if (p.side == "LONG") max(p.peakPrice, p.lastPrice) else min(p.peakPrice, p.lastPrice)
            val targetHit = if (p.side == "LONG") p.lastPrice >= p.target else p.lastPrice <= p.target
            val updated = p.copy(peakPrice = peak, targetReached = p.targetReached || targetHit)
            val netNow = mark(updated)
            val minimumProfitFloor = NetProfitPolicy.marketPriceForNetTarget(
                updated.side, updated.entry, NetProfitPolicy.MIN_ACTIONABLE_NET_TARGET_PCT,
                updated.feeRate, updated.slipRate
            )
            val minimumProfitArmed = PaperExitPolicy.decideMinimumProfitArmed(
                updated.side, updated.peakPrice, minimumProfitFloor
            )
            val reason = PaperExitPolicy.closeReason(
                updated.side, updated.lastPrice, updated.stop, updated.target, netNow,
                updated.openedAt, System.currentTimeMillis(),
                minimumProfitFloor, minimumProfitArmed
            )
            if (reason != null) {
                val exit = if (updated.side == "LONG") updated.lastPrice * (1.0 - updated.slipRate)
                    else updated.lastPrice * (1.0 + updated.slipRate)
                val gross = (if (updated.side == "LONG") exit - updated.entry else updated.entry - exit) *
                    updated.qty * fxRate
                val exitNotional = exit * updated.qty * fxRate
                val exitFee = exitNotional * updated.feeRate
                closed.add(ClosedTrade(
                    updated.symbol, updated.side, updated.entry, exit,
                    gross - updated.entryCost - exitFee + updated.fundingPnlInr, reason, System.currentTimeMillis(),
                    updated.openedAt, updated.entry * updated.qty * fxRate
                ))
            } else {
                survivors.add(updated)
            }
        }
        if (closed.isNotEmpty()) history = (closed.reversed() + history).take(300)
        positions = survivors
    }

        @Synchronized
    fun close(p: PaperPosition) {
        val exit = if (p.side == "LONG") p.lastPrice * (1.0 - p.slipRate)
            else p.lastPrice * (1.0 + p.slipRate)
        val pnl = mark(p)
        history = listOf(ClosedTrade(
            p.symbol, p.side, p.entry, exit, pnl, "Manual paper close", System.currentTimeMillis(),
            p.openedAt, p.entry * p.qty * BinancePublic.usdtInrRate()
        )) + history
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
    @Synchronized fun reset() { positions = emptyList(); history = emptyList(); tradesToday = 0; processedSignalKeys.clear(); persist() }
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
    private val lastMarkPollAtBySymbol = ConcurrentHashMap<String, Long>()
    private var positionWatchdogJob: kotlinx.coroutines.Job? = null
    private var markFallbackJob: kotlinx.coroutines.Job? = null
    @Volatile private var lastPricePersistAt: Long = 0L
    @Volatile private var lastPremiumPersistAt: Long = 0L

    override fun onCreate() {
        super.onCreate()
        paper = PaperEngine(this)
        createChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_CLOSE_POSITION) {
            val prefs = getSharedPreferences("spled_bg_status", MODE_PRIVATE)
            paper.reloadFromDisk()
            val positionId = intent.getStringExtra(EXTRA_POSITION_ID).orEmpty()
            paper.positions.firstOrNull { it.id == positionId }?.let { paper.close(it) }
            val wasRunning = prefs.getBoolean("running", false) && worker?.isActive == true
            if (!wasRunning) {
                prefs.edit().putBoolean("running", false).putBoolean("monitor_only", true)
                    .putString("status", "Paper position closed · market monitor active").apply()
            }
            startForeground(NOTIFICATION_ID, notification("Paper position update · existing positions remain monitored"))
            val chart = prefs.getString("chart_symbol", "BTCUSDT") ?: "BTCUSDT"
            val saved = prefs.getStringSet("ticker_symbols", emptySet())?.toList().orEmpty()
            startTickerMonitor((paper.positions.map { it.symbol } + chart + saved).distinct())
            startPositionWatchdog()
            return START_STICKY
        }
        if (intent?.action == ACTION_RESET_PAPER) {
            worker?.cancel()
            worker = null
            paper.reloadFromDisk()
            paper.reset()
            val prefs = getSharedPreferences("spled_bg_status", MODE_PRIVATE)
            prefs.edit().putBoolean("running", false).putBoolean("monitor_only", true)
                .putString("status", "Paper wallet reset · market monitor active").apply()
            startForeground(NOTIFICATION_ID, notification("Paper wallet reset · manual scan only"))
            val chart = prefs.getString("chart_symbol", "BTCUSDT") ?: "BTCUSDT"
            val saved = prefs.getStringSet("ticker_symbols", emptySet())?.toList().orEmpty()
            startTickerMonitor((listOf(chart) + saved).distinct())
            startPositionWatchdog()
            return START_STICKY
        }
        if (intent?.action == ACTION_STOP) {
            // Pause new scans/entries only. Never tear down the mark feed or the
            // 15-minute exit watchdog while a virtual position is still open.
            worker?.cancel()
            worker = null
            val prefs = getSharedPreferences("spled_bg_status", MODE_PRIVATE)
            val chartSymbol = prefs.getString("chart_symbol", "BTCUSDT") ?: "BTCUSDT"
            val savedSymbols = prefs.getStringSet("ticker_symbols", emptySet())?.toList().orEmpty()
            val monitored = (paper.positions.map { it.symbol } + chartSymbol + savedSymbols).distinct()
            prefs.edit()
                .putBoolean("running", false)
                .putBoolean("monitor_only", true)
                .putString("status", "Paper scan paused · existing positions remain monitored")
                .apply()
            startForeground(NOTIFICATION_ID, notification(
                "Paper scan paused · mark feed and 15-minute exits remain active"
            ))
            startTickerMonitor(monitored)
            startPositionWatchdog()
            return START_STICKY
        }
        val bgPrefs = getSharedPreferences("spled_bg_status", MODE_PRIVATE)
        val monitorOnly = intent?.action == ACTION_MONITOR ||
            (intent?.action == null && bgPrefs.getBoolean("monitor_only", false))
        if (monitorOnly) {
            paper.reloadFromDisk()
            bgPrefs.edit().putBoolean("running", false).putBoolean("monitor_only", true)
                .putString("status", "Live market monitor active · manual execution only").apply()
            startForeground(NOTIFICATION_ID, notification("Live USDⓈ-M market monitoring · manual execution only"))
            val chartSymbol = bgPrefs.getString("chart_symbol", "BTCUSDT") ?: "BTCUSDT"
            val savedSymbols = bgPrefs.getStringSet("ticker_symbols", emptySet())?.toList().orEmpty()
            startTickerMonitor((paper.positions.map { it.symbol } + chartSymbol + savedSymbols).distinct())
            startPositionWatchdog()
            return START_STICKY
        }
        bgPrefs.edit().putBoolean("running", true).putBoolean("monitor_only", false).apply()
        startForeground(NOTIFICATION_ID, notification("Starting virtual market scan…"))
        startPositionWatchdog()
        if (worker?.isActive != true) {
            worker = serviceScope.launch {
                while (kotlinx.coroutines.currentCoroutineContext().isActive) {
                    try {
                        val result = BinancePublic.scan(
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
                        paper.updatePremiums(result.futuresPremiums)
                        paper.enter(result.signals)
                        val chartSymbol = getSharedPreferences("spled_bg_status", MODE_PRIVATE)
                            .getString("chart_symbol", "BTCUSDT") ?: "BTCUSDT"
                        val monitorSymbols = (
                            paper.positions.map { it.symbol } +
                                chartSymbol +
                                result.signals.take(MAX_MANUAL_SIGNAL_SLOTS).map { it.symbol } +
                                result.prices.keys
                            ).distinct().take(250)
                        getSharedPreferences("spled_bg_status", MODE_PRIVATE).edit()
                            .putStringSet("ticker_symbols", monitorSymbols.toSet()).apply()
                        startTickerMonitor(monitorSymbols)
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

    /** Checks the 15-minute paper exit deadline independently of network I/O. */
    private fun startPositionWatchdog() {
        if (positionWatchdogJob?.isActive != true) {
            positionWatchdogJob = serviceScope.launch {
                while (kotlinx.coroutines.currentCoroutineContext().isActive) {
                    paper.checkExitClock()
                    kotlinx.coroutines.delay(1_000L)
                }
            }
        }

        // Mark refresh is deliberately a separate job: slow REST calls must not delay
        // the time-based exit loop for a paper position.
        if (markFallbackJob?.isActive != true) {
            markFallbackJob = serviceScope.launch {
                while (kotlinx.coroutines.currentCoroutineContext().isActive) {
                    val now = System.currentTimeMillis()
                    val duePositions = paper.positions.toList().filter { position ->
                        val cached = liveFuturesPremiums[position.symbol]
                        val markAge = if (cached == null) Long.MAX_VALUE else now - cached.updatedAt
                        val lastPoll = lastMarkPollAtBySymbol[position.symbol] ?: 0L
                        markAge > LiveMarketDataFreshnessPolicy.MAX_LIVE_AGE_MS &&
                            now - lastPoll >= 5_000L
                    }
                    val refreshes = coroutineScope {
                        duePositions.map { position ->
                            async(Dispatchers.IO) {
                                val requestStartedAt = System.currentTimeMillis()
                                lastMarkPollAtBySymbol[position.symbol] = requestStartedAt
                                Triple(
                                    position.symbol,
                                    requestStartedAt,
                                    runCatching { BinancePublic.fetchPremiumIndex(position.symbol) }.getOrNull()
                                )
                            }
                        }.awaitAll()
                    }
                    var changed = false
                    for ((symbol, requestStartedAt, fresh) in refreshes) {
                        if (fresh == null) continue
                        // A WebSocket mark received while the REST request was in flight
                        // is newer evidence; never replace it with the slower REST response.
                        val websocketUpdate = liveFuturesPremiums[symbol]
                        if (websocketUpdate != null && websocketUpdate.updatedAt > requestStartedAt) continue
                        liveFuturesPremiums[symbol] = fresh
                        paper.updatePremiums(mapOf(symbol to fresh))
                        changed = true
                    }
                    if (changed) {
                        val payload = JSONObject()
                        liveFuturesPremiums.forEach { (symbol, value) ->
                            payload.put(symbol, JSONObject()
                                .put("markPrice", value.markPrice)
                                .put("indexPrice", value.indexPrice)
                                .put("fundingRate", value.fundingRate)
                                .put("nextFundingTime", value.nextFundingTimeMs)
                                .put("updatedAt", value.updatedAt))
                        }
                        getSharedPreferences("spled_bg_status", MODE_PRIVATE).edit()
                            .putString("futures_premium", payload.toString())
                            .putLong("last_tick", System.currentTimeMillis())
                            .putString("ticker_state", "USDⓈ-M · per-position mark REST fallback active")
                            .apply()
                    }
                    kotlinx.coroutines.delay(5_000L)
                }
            }
        }
    }

    /** Maintains the ticker stream with a bounded reconnect backoff; avoids cancelling a healthy
     * socket repeatedly while its first market tick is still arriving. */
    private fun startTickerMonitor(symbols: List<String>) {
        val nextSymbols = symbols.distinct().take(250)
        val sameTickerUniverse = nextSymbols.size == tickerSymbols.size &&
            nextSymbols.toSet() == tickerSymbols.toSet()
        val sameMarkPriority = nextSymbols.take(MAX_MARK_PRICE_STREAMS).toSet() ==
            tickerSymbols.take(MAX_MARK_PRICE_STREAMS).toSet()
        if (sameTickerUniverse && sameMarkPriority && tickerReconnectJob?.isActive == true) return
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
                            lastMarkPollAtBySymbol[symbol] = now
                            if (paper.positions.any { it.symbol == symbol }) {
                                paper.updatePremiums(mapOf(symbol to premium))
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
        .setSmallIcon(android.R.drawable.stat_notify_sync).setContentTitle("SPLED TRADING · MARKET DATA")
        .setContentText(message).setStyle(NotificationCompat.BigTextStyle().bigText(message))
        .setOngoing(true).setOnlyAlertOnce(true).build()

    override fun onDestroy() { positionWatchdogJob?.cancel(); markFallbackJob?.cancel(); tickerReconnectJob?.cancel(); tickerSocket?.close(1000, "Service stopped"); worker?.cancel(); serviceScope.cancel(); super.onDestroy() }
    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        const val ACTION_START = "com.spledtrading.app.BG_START"
        const val ACTION_STOP = "com.spledtrading.app.BG_STOP"
        const val ACTION_MONITOR = "com.spledtrading.app.BG_MONITOR_ONLY"
        const val ACTION_CLOSE_POSITION = "com.spledtrading.app.BG_CLOSE_POSITION"
        const val ACTION_RESET_PAPER = "com.spledtrading.app.BG_RESET_PAPER"
        const val EXTRA_POSITION_ID = "position_id"
        private const val CHANNEL_ID = "spled_paper_background"
        private const val NOTIFICATION_ID = 2501
    }
}

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val engine = PaperEngine(this)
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
    var livePriceUpdatedAt by remember { mutableStateOf(emptyMap<String, Long>()) }
    var futuresPremiums by remember { mutableStateOf(emptyMap<String, FuturesPremium>()) }
    var localNowMs by remember { mutableLongStateOf(System.currentTimeMillis()) }
    var exchangeNowMs by remember { mutableLongStateOf(0L) }
    var tickerState by remember { mutableStateOf("USDⓈ-M ticker waiting for scan") }
    var updated by remember { mutableStateOf("—") }
    var running by remember { mutableStateOf(false) }
    var scanning by remember { mutableStateOf(false) }
    var reconnectRequested by remember { mutableStateOf(false) }
    var showHistory by remember { mutableStateOf(false) }
    var mode by remember { mutableStateOf("VIRTUAL") }
    var selectedSymbol by remember { mutableStateOf("BTCUSDT") }
    var interval by remember { mutableStateOf("3m") }
    var candles by remember { mutableStateOf(emptyList<OhlcCandle>()) }
    var chartError by remember { mutableStateOf("") }
    var rejectionReasons by remember { mutableStateOf(emptyMap<String, Int>()) }
    var lastManualScanAt by remember { mutableStateOf("Not scanned yet") }
    var lastManualScanFxRate by remember { mutableStateOf(BinancePublic.usdtInrRate()) }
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
            val result = BinancePublic.scan(onProgress = { completed, total ->
                context.getSharedPreferences("spled_bg_status", Context.MODE_PRIVATE).edit()
                    .putInt("scan_progress", completed).putInt("scan_total", total).apply()
            })
            // Only this user-triggered scan replaces the immutable live-signal snapshot.
            signals = result.signals.toList()
            lastManualScanAt = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
            lastManualScanFxRate = BinancePublic.usdtInrRate()
            futuresPremiums = result.futuresPremiums
            discovered = result.discovered
            analysed = result.analysed
            rejectionReasons = result.rejectionReasons
            trackedSymbols = result.prices.keys.toList()
            // Do not write paper ledger data from the Activity's separate PaperEngine
            // instance. The foreground service is the single owner of positions/funding.
            // Paper auto entries are owned only by the foreground service; manual refresh is display-only.
            if (!running) {
                val monitorSymbols = (
                    engine.positions.map { it.symbol } +
                        selectedSymbol +
                        result.signals.take(MAX_MANUAL_SIGNAL_SLOTS).map { it.symbol } +
                        result.prices.keys
                    ).distinct().take(250).toSet()
                context.getSharedPreferences("spled_bg_status", Context.MODE_PRIVATE).edit()
                    .putStringSet("ticker_symbols", monitorSymbols)
                    .putBoolean("monitor_only", true)
                    .apply()
                val monitorIntent = Intent(context, TradingForegroundService::class.java)
                    .setAction(TradingForegroundService.ACTION_MONITOR)
                if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(monitorIntent)
                else context.startService(monitorIntent)
            }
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
            scanProgress = bgPrefs.getInt("scan_progress", scanProgress)
            scanTotal = bgPrefs.getInt("scan_total", scanTotal)
            tickerState = bgPrefs.getString("ticker_state", tickerState) ?: tickerState
            val nowMs = System.currentTimeMillis()
            localNowMs = nowMs
            exchangeNowMs = BinancePublic.currentExchangeTimeMs()
            val liveTickAt = bgPrefs.getLong("last_tick", 0L)
            val priceJson = runCatching { JSONObject(bgPrefs.getString("live_prices", "{}") ?: "{}") }.getOrNull()
            if (priceJson != null) {
                val next = mutableMapOf<String, Double>()
                val nextTimestamps = mutableMapOf<String, Long>()
                priceJson.keys().forEach { key ->
                    val row = priceJson.optJSONObject(key)
                    // Only the timestamped payload format is trusted. Legacy scalar values
                    // are discarded until a new per-symbol WebSocket tick is received.
                    val px = row?.optDouble("price", Double.NaN) ?: Double.NaN
                    val updatedAt = row?.optLong("updatedAt", 0L) ?: 0L
                    if (px.isFinite() && px > 0.0 &&
                        LiveMarketDataFreshnessPolicy.isFresh(updatedAt, nowMs)
                    ) {
                        next[key] = px
                        nextTimestamps[key] = updatedAt
                    }
                }
                // Empty means every persisted tick has expired; never keep an old chart price visible.
                livePrices = next
                livePriceUpdatedAt = nextTimestamps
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
                        Text("USDⓈ-M FUTURES INTELLIGENCE · by Sampad · v2.9.16", fontSize = 9.sp, color = Gold)
                    }
                    Column(horizontalAlignment = Alignment.End) {
                        val liveFeedActive = livePrices.isNotEmpty() && livePriceUpdatedAt.values.any {
                            LiveMarketDataFreshnessPolicy.isFresh(it, localNowMs)
                        }
                        Text(
                            when { running -> "● PAPER AUTO"; liveFeedActive -> "● LIVE DATA"; else -> "● PAUSED" },
                            color = if (running || liveFeedActive) Green else Muted,
                            fontSize = 10.sp, fontWeight = FontWeight.Bold
                        )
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
                                            Text(if (mode == "VIRTUAL") "₹350,000 simulated wallet · no real orders" else "Read-only preview · real order execution is disabled", color = if (mode == "VIRTUAL") Green else Color(0xFFFFD58A), fontSize = 10.sp)
                                        }
                                    }
                                }
                                item {
                                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                        Button(onClick = { scope.launch { doScan() } }, enabled = !scanning, modifier = Modifier.weight(1f)) { Text(if (scanning) "Scanning…" else "Scan market") }
                                        Button(onClick = { if (mode == "VIRTUAL") { running = true; status = "Virtual background service starting"; context.getSharedPreferences("spled_bg_status", Context.MODE_PRIVATE).edit().putBoolean("monitor_only", false).apply(); val i = Intent(context, TradingForegroundService::class.java).setAction(TradingForegroundService.ACTION_START); if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(i) else context.startService(i) } else status = "Real mode is read-only" }, enabled = mode == "VIRTUAL", modifier = Modifier.weight(1f)) { Text("Start Auto") }
                                        OutlinedButton(onClick = { running = false; context.startService(Intent(context, TradingForegroundService::class.java).setAction(TradingForegroundService.ACTION_STOP)); status = "Auto paper paused" }) { Text("Pause") }
                                    }
                                }
                                item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    MetricCard("Virtual capital", if (mode == "VIRTUAL") "₹350,000" else "Read only", Modifier.weight(1f))
                                    MetricCard("Simulated equity", if (mode == "VIRTUAL") inr(START_CAPITAL + engine.realised() + engine.unrealised()) else "—", Modifier.weight(1f))
                                } }
                                item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    MetricCard("Today's P&L", if (mode == "VIRTUAL") inr(engine.dailyPnl()) else "—", Modifier.weight(1f), if (mode == "VIRTUAL") engine.dailyPnl() >= 0 else null)
                                    MetricCard("Open positions", "${engine.positions.size} / 5", Modifier.weight(1f))
                                } }
                                item { ChartPanel(selectedSymbol, interval, candles, chartError, livePrices[selectedSymbol], futuresPremiums[selectedSymbol], tickerState, { interval = it }, { selectedSymbol = it }) }
                                item { SignalPanel(signals, lastManualScanAt, lastManualScanFxRate, livePrices, livePriceUpdatedAt, futuresPremiums, localNowMs, exchangeNowMs) }
                                item { Text("$status · Deep scan ${if (scanTotal > 0) "$scanProgress/$scanTotal contracts" else "not started"} · Live price tick $updated", color = Muted, fontSize = 10.sp) }
                            }
                            1 -> {
                                item { PageHeading("Markets", "Live prices, charts and opportunities") }
                                item { ChartPanel(selectedSymbol, interval, candles, chartError, livePrices[selectedSymbol], futuresPremiums[selectedSymbol], tickerState, { interval = it }, { selectedSymbol = it }) }
                                item {
                                    PremiumCard("MARKET SCANNER", "Universe $discovered · Deep analysis ${if (scanning || (scanTotal > 0 && scanProgress < scanTotal)) "$scanProgress/$scanTotal" else "$analysed"} · Ticker monitor ${trackedSymbols.size}") {
                                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) { Text("API status", color = Muted); Text(apiStatus, color = Green, fontSize = 11.sp) }
                                        Button(onClick = { scope.launch { doScan() } }, enabled = !scanning, modifier = Modifier.fillMaxWidth()) { Text(if (scanning) "Deep scanning…" else "Run full market scan") }
                                        if (scanning && scanTotal > 0) Text("Deep scanning contracts: $scanProgress / $scanTotal", color = Gold, fontSize = 10.sp)
                                    }
                                }
                                item { SignalPanel(signals, lastManualScanAt, lastManualScanFxRate, livePrices, livePriceUpdatedAt, futuresPremiums, localNowMs, exchangeNowMs) }
                                item { PremiumCard("REJECTION DIAGNOSTICS", "Why candidates did not qualify") {
                                    if (rejectionReasons.isEmpty()) Text("Run a scan to populate diagnostics.", color = Muted, fontSize = 11.sp)
                                    rejectionReasons.forEach { (reason, count) -> Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) { Text(reason, color = Muted, fontSize = 10.sp, modifier = Modifier.weight(1f)); Text(count.toString(), color = Color.White, fontSize = 10.sp) } }
                                } }
                            }
                            2 -> {
                                item { PageHeading("Portfolio", "Virtual positions and performance") }
                                item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { MetricCard("Realised P&L", inr(engine.realised()), Modifier.weight(1f), engine.realised() >= 0); MetricCard("Unrealised P&L", inr(engine.unrealised()), Modifier.weight(1f), engine.unrealised() >= 0) } }
                                item {
                                    val validation = engine.forwardValidationStats()
                                    PremiumCard("FORWARD PAPER VALIDATION · 2.9.9 STRATEGY EPOCH", "Strategy sample continues across later reliability-only builds") {
                                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                            MetricCard("Closed trades", validation.trades.toString(), Modifier.weight(1f))
                                            MetricCard("Win rate", validation.winRatePct?.let { "%.1f%%".format(it) } ?: "—", Modifier.weight(1f))
                                            MetricCard("Avg net / trade", validation.averageNetPct?.let { "%+.3f%%".format(it) } ?: "—", Modifier.weight(1f))
                                        }
                                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                            MetricCard("Profit factor", validation.profitFactor?.let { "%.2f".format(it) } ?: "—", Modifier.weight(1f))
                                            MetricCard("Closed-trade DD", validation.closedTradeDrawdownPct?.let { "%.2f%%".format(it) } ?: "—", Modifier.weight(1f))
                                        }
                                        Text("LONG ${validation.long.trades} trades · ${validation.long.winRatePct?.let { "%.1f%%".format(it) } ?: "n/a"} wins    SHORT ${validation.short.trades} trades · ${validation.short.winRatePct?.let { "%.1f%%".format(it) } ?: "n/a"} wins", color = Muted, fontSize = 10.sp)
                                        Text("Realised paper outcomes include the configured fees and estimated slippage. This is a forward-test record, not a real-trading approval; open-trade drawdown and historical walk-forward validation are separate.", color = Color(0xFFFFD58A), fontSize = 9.sp)
                                    }
                                }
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
                                        TextButton(onClick = { context.startService(Intent(context, TradingForegroundService::class.java).setAction(TradingForegroundService.ACTION_CLOSE_POSITION).putExtra(TradingForegroundService.EXTRA_POSITION_ID, p.id)) }) { Text("Close paper position", color = Gold) }
                                        HorizontalDivider(color = Panel2)
                                    }
                                } }
                                item { PremiumCard("TRADE HISTORY", "Completed virtual trades") {
                                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { TextButton(onClick = { showHistory = !showHistory }) { Text(if (showHistory) "Hide history" else "Show history") }; TextButton(onClick = { context.startService(Intent(context, TradingForegroundService::class.java).setAction(TradingForegroundService.ACTION_RESET_PAPER)) }) { Text("Reset wallet") } }
                                    if (showHistory) engine.history.take(50).forEach { t -> Row(Modifier.fillMaxWidth().padding(vertical = 5.dp), verticalAlignment = Alignment.CenterVertically) { Column(Modifier.weight(1f)) { Text("${t.symbol} · ${t.side}", color = Color.White, fontSize = 11.sp); Text(t.reason, color = Muted, fontSize = 9.sp) }; Text(inr(t.pnl), color = if (t.pnl >= 0) Green else Red, fontWeight = FontWeight.Bold) } }
                                } }
                            }
                            3 -> {
                                item { PageHeading("Technical Lab", "Adaptive short-term movement engine") }
                                item { PremiumCard("TECHNICAL-ONLY MODE", "No ML dependency or model-generated direction") {
                                    Text("Base direction uses completed 3-minute bars. 15m/1h trend, BOS/liquidity sweeps, taker-flow, BTC relative strength, OI and order-book depth refine ranking softly.", color = Green, fontSize = 12.sp)
                                    Text("EMA 8/21 · RSI7 slope · MACD · RVOL · VWAP · ATR/ADX/DMI · candle structure · live bid/ask and wrong-way checks.", color = Muted, fontSize = 10.sp)
                                    Spacer(Modifier.height(8.dp))
                                    Text("3m closed-bar direction · max 0.45% gross target · minimum 1:1 net reward/risk · 15m hard exit. No win-rate guarantee.", color = Color(0xFFFFD58A), fontSize = 10.sp)
                                } }
                                item { SignalPanel(signals, lastManualScanAt, lastManualScanFxRate, livePrices, livePriceUpdatedAt, futuresPremiums, localNowMs, exchangeNowMs) }
                            }
                            else -> {
                                item { PageHeading("Settings", "Execution controls and app status") }
                                item { PremiumCard("EXECUTION SAFETY", "Virtual mode only · real orders disabled") {
                                    Text("Current mode: $mode", color = Color.White, fontSize = 12.sp)
                                    Text("Real account connection and real order placement are not implemented.", color = Muted, fontSize = 10.sp)
                                } }
                                item { PremiumCard("RISK CONTROLS", "USDⓈ-M perpetual paper simulation · mark-price valuation · no live orders") {
                                    Text("Maximum positions: $MAX_OPEN_POSITIONS · ₹50,000 notional cap per position · max 5x leverage", color = Muted, fontSize = 11.sp)
                                    Text("Paper positions have no time-based auto-close: they stay open until structural stop, net take-profit or manual close. Mark price, max 5x leverage, risk ceilings and funding accounting remain active.", color = Muted, fontSize = 10.sp)
                                    Text("Manual sizing profile: ₹12,000 capital · 5x max leverage · ₹150 default risk per slot · ₹250 hard per-trade cap · ₹750 aggregate open-risk cap.", color = Muted, fontSize = 10.sp)
                                    Text("Up to five manual slots reserve ₹2,400 margin each. Signal cards show estimated rounded quantity after fees, spread and stop slippage; check current open risk before every trade.", color = Muted, fontSize = 9.sp)
                                    Text("USDT/INR reference is refreshed daily; approximate conversion only. Rates by ExchangeRate-API.", color = Muted, fontSize = 9.sp)
                                    Text("Upgrade migration clears old virtual open positions; older history is converted for display only and excluded from the new validation sample.", color = Muted, fontSize = 9.sp)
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
        Row(horizontalArrangement = Arrangement.spacedBy(2.dp)) { listOf("3m", "5m", "15m", "1h", "4h", "1d").forEach { tf -> TextButton(onClick = { onInterval(tf) }, contentPadding = PaddingValues(horizontal = 5.dp, vertical = 0.dp)) { Text(tf, color = if (interval == tf) Gold else Muted, fontSize = 10.sp) } } }
        CandleChart(candles)
        if (error.isNotBlank()) Text(error, color = Red, fontSize = 9.sp)
        Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) { listOf("BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT").forEach { sym -> OutlinedButton(onClick = { onSymbol(sym) }, contentPadding = PaddingValues(horizontal = 7.dp, vertical = 0.dp)) { Text(sym.removeSuffix("USDT"), fontSize = 9.sp) } } }
    }
}

@Composable
private fun SignalPanel(
    signals: List<Signal>,
    lastManualScanAt: String,
    usdtInrRate: Double,
    livePrices: Map<String, Double>,
    livePriceUpdatedAt: Map<String, Long>,
    futuresPremiums: Map<String, FuturesPremium>,
    localNowMs: Long,
    exchangeNowMs: Long
) {
    // Immutable result from the last successful manual scan.
    // Ticker updates and background paper scans never mutate this list.
    PremiumCard("LIVE SIGNAL FEED · MANUAL SCAN SNAPSHOT", "Last manual scan: $lastManualScanAt · list changes only when you scan again") {
        Text(
            "Manual risk profile: ₹12,000 capital · max 5x · default ₹150 risk per slot · ₹250 hard per-trade cap · ₹750 aggregate risk.",
            color = Muted, fontSize = 9.sp
        )
        Text(
            "Fixed entry, target, stop and quantity guide remain frozen for this scan. Live chart prices continue separately; verify the current price manually before execution.",
            color = Color(0xFFFFD58A), fontSize = 9.sp
        )
        if (signals.isEmpty()) {
            Text("No qualifying setup was found in the last manual scan. Run Scan Market to replace this snapshot.", color = Muted, fontSize = 11.sp)
        } else {
            signals.take(10).forEach { signal ->
                val currentLivePrice = livePrices[signal.symbol]
                val liveTickAt = livePriceUpdatedAt[signal.symbol] ?: 0L
                val premium = futuresPremiums[signal.symbol]
                val signalActionable = currentLivePrice != null && premium != null &&
                    SignalDisplayFreshnessPolicy.isActionable(
                        side = signal.side,
                        sourceCandleCloseTimeMs = signal.sourceCandleCloseTimeMs,
                        entry = signal.entry,
                        stop = signal.stop,
                        target = signal.target,
                        livePrice = currentLivePrice,
                        livePriceUpdatedAtMs = liveTickAt,
                        markPrice = premium.markPrice,
                        markUpdatedAtMs = premium.updatedAt,
                        localNowMs = localNowMs,
                        exchangeNowMs = exchangeNowMs
                    )
                val plan = ManualRiskSizingPolicy.plan(
                    entry = signal.entry,
                    stop = signal.stop,
                    side = signal.side,
                    usdtInrRate = usdtInrRate,
                    spreadPct = signal.spreadPct,
                    quantityStepSize = signal.quantityStepSize,
                    minQuantity = signal.minQuantity
                )
                Column(Modifier.fillMaxWidth().padding(vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(signal.symbol, color = Color.White, fontWeight = FontWeight.Bold)
                            Text(signal.reason, color = Muted, fontSize = 9.sp, maxLines = 4)
                        }
                        Column(horizontalAlignment = Alignment.End) {
                            Text(signal.side, color = if (signal.side == "LONG") Green else Color(0xFFFF9C76), fontWeight = FontWeight.Bold)
                            Text("CONFLUENCE ${signal.score.toInt()}/98", color = Gold, fontSize = 10.sp)
                        }
                    }
                    Text(
                        if (signalActionable) "ENTRY WINDOW OPEN · last/mark fresh; bid/ask checked at scan"
                        else "NOT ACTIONABLE · 1m confirmation/price snapshot expired or moved — rescan",
                        color = if (signalActionable) Green else Color(0xFFFFD58A),
                        fontSize = 9.sp,
                        fontWeight = FontWeight.Bold
                    )
                    Text(
                        "Live ${currentLivePrice?.let { price(it) } ?: "—"} · Mark ${premium?.markPrice?.let { price(it) } ?: "—"}",
                        color = Muted,
                        fontSize = 9.sp
                    )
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
                    if (plan != null) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Column(Modifier.weight(1f)) {
                                Text("APPROX QTY", color = Gold, fontSize = 8.sp)
                                Text(price(plan.quantity), color = Color.White, fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
                            }
                            Column(Modifier.weight(1f)) {
                                Text("NOTIONAL", color = Muted, fontSize = 8.sp)
                                Text(inr(plan.notionalInr), color = Color.White, fontSize = 11.sp)
                            }
                            Column(Modifier.weight(1f)) {
                                Text("MARGIN · 5x", color = Muted, fontSize = 8.sp)
                                Text(inr(plan.marginInr), color = Color.White, fontSize = 11.sp)
                            }
                        }
                        Text(
                            "Estimated stop loss including fees/slippage: ${inr(plan.estimatedStopRiskInr)} · exchange lot step applied. Approximate manual guide only.",
                            color = Color(0xFFFFD58A), fontSize = 8.sp
                        )
                    } else {
                        Text("Manual quantity unavailable: invalid stop, missing lot-size filter or non-tradable minimum quantity.", color = Color(0xFFFFD58A), fontSize = 8.sp)
                    }
                    Text(
                        "Mark ${price(signal.markPrice)} · funding ${"%.4f".format(signal.fundingRate * 100.0)}% · spread ${"%.3f".format(signal.spreadPct)}% · stop distance ${"%.2f".format(signal.stopPct)}% · net-profit retracement lock · max hold 15m",
                        color = Muted, fontSize = 8.sp
                    )
                    Text(
                        "1m continuation was confirmed at scan; this window expires after 60s. Bid/ask is a scan-time snapshot, so re-check the live exchange quote before manual execution.",
                        color = Muted, fontSize = 8.sp
                    )
                }
                HorizontalDivider(color = Panel2)
            }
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
private fun inr(n:Double):String = "₹"+DecimalFormat("#,##0.00").format(n)
private fun price(n:Double):String = DecimalFormat("0.########").format(n)
private fun markPosition(p:PaperPosition):Double {
    val netPct = NetProfitPolicy.netReturnPct(p.side, p.entry, p.lastPrice, p.feeRate, p.slipRate) ?: return 0.0
    return p.exposureInr * netPct / 100.0
}
