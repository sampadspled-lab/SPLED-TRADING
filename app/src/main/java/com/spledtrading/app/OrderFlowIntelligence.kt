package com.spledtrading.app

import java.util.ArrayDeque
import java.util.TreeMap
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

internal data class OrderFlowLevel(val price: Double, val quantity: Double)
internal data class OrderFlowDepthSnapshot(
    val lastUpdateId: Long,
    val bids: List<OrderFlowLevel>,
    val asks: List<OrderFlowLevel>,
    val receivedAtMs: Long
)
internal data class OrderFlowDepthUpdate(
    val firstUpdateId: Long,
    val finalUpdateId: Long,
    val previousFinalUpdateId: Long,
    val bids: List<OrderFlowLevel>,
    val asks: List<OrderFlowLevel>,
    val eventTimeMs: Long
)
internal data class OrderFlowAggressorTrade(
    val price: Double,
    val quantity: Double,
    /** Binance aggTrade m=true means the buyer was maker, so the taker was selling. */
    val buyerIsMaker: Boolean,
    val eventTimeMs: Long
)
internal data class OrderFlowLiquidation(
    /** BUY is a forced buy-to-close of shorts; SELL is a forced sell-to-close of longs. */
    val orderSide: String,
    val notional: Double,
    val eventTimeMs: Long
)
internal data class OrderFlowMetrics(
    val observedAtMs: Long,
    val bookAgeMs: Long,
    val bestBidPrice: Double,
    val bestAskPrice: Double,
    val midPrice: Double,
    val spreadPct: Double,
    val depthImbalance: Double,
    val orderFlowImbalance: Double,
    val takerBuyRatio: Double,
    val signedTradePressure: Double,
    val micropriceBiasPct: Double,
    val potentialBuyAbsorption: Boolean,
    val potentialSellAbsorption: Boolean,
    val observedLongLiquidationNotional: Double,
    val observedShortLiquidationNotional: Double,
    val observedLiquidationSkew: Double,
    val liquidationSnapshotCount: Int,
    val tradeCount: Int
)

/**
 * Reconstructs a Binance USD-M local depth book and combines it with recent
 * aggregate trades. A book is not usable until the REST snapshot is bridged to
 * the buffered diff stream and every subsequent pu matches the previous u.
 *
 * Metrics are short-lived context only. A stale/unsynchronised book returns null.
 */
internal class OrderFlowIntelligence {
    private val bids = TreeMap<Double, Double>(Comparator { left, right -> right.compareTo(left) })
    private val asks = TreeMap<Double, Double>()
    private val pendingDepth = ArrayDeque<OrderFlowDepthUpdate>()
    private val ofiSamples = ArrayDeque<Pair<Long, Double>>()
    private val trades = ArrayDeque<OrderFlowAggressorTrade>()
    private val liquidations = ArrayDeque<OrderFlowLiquidation>()
    private val midHistory = ArrayDeque<Pair<Long, Double>>()

    private var lastUpdateId = 0L
    private var awaitingSnapshot = true
    private var awaitingBridge = true
    private var lastBookEventAtMs = 0L
    private var lastAnyEventAtMs = 0L

    @Synchronized
    fun onDepthUpdate(update: OrderFlowDepthUpdate): Boolean {
        if (!valid(update)) {
            invalidate()
            return true
        }
        lastAnyEventAtMs = max(lastAnyEventAtMs, update.eventTimeMs)
        if (awaitingSnapshot) {
            enqueuePending(update)
            return true
        }
        if (awaitingBridge) {
            if (update.finalUpdateId < lastUpdateId) return false
            if (update.firstUpdateId <= lastUpdateId && update.finalUpdateId >= lastUpdateId) {
                applyLevels(update)
                lastUpdateId = update.finalUpdateId
                awaitingBridge = false
                lastBookEventAtMs = max(lastBookEventAtMs, update.eventTimeMs)
                val bestBid = bids.firstKeyOrNull()
                val bestAsk = asks.firstKeyOrNull()
                if (bestBid == null || bestAsk == null || bestBid >= bestAsk) {
                    invalidate()
                    enqueuePending(update)
                    return true
                }
                midHistory.addLast(update.eventTimeMs to ((bestBid + bestAsk) / 2.0))
                return false
            }
            invalidate()
            enqueuePending(update)
            return true
        }
        if (update.finalUpdateId <= lastUpdateId) return false
        if (update.previousFinalUpdateId != lastUpdateId) {
            invalidate()
            enqueuePending(update)
            return true
        }
        applyUpdate(update)
        return awaitingSnapshot
    }

    /** Returns true only when the snapshot and buffered stream form a valid sequence. */
    @Synchronized
    fun installSnapshot(snapshot: OrderFlowDepthSnapshot): Boolean {
        if (snapshot.lastUpdateId <= 0L || snapshot.receivedAtMs <= 0L ||
            snapshot.bids.isEmpty() || snapshot.asks.isEmpty() ||
            snapshot.bids.any { !valid(it) } || snapshot.asks.any { !valid(it) }
        ) {
            invalidate()
            return false
        }
        bids.clear()
        asks.clear()
        snapshot.bids.forEach { setLevel(bids, it) }
        snapshot.asks.forEach { setLevel(asks, it) }
        if (bids.isEmpty() || asks.isEmpty() || bids.firstKey() >= asks.firstKey()) {
            invalidate()
            return false
        }
        lastUpdateId = snapshot.lastUpdateId
        lastBookEventAtMs = snapshot.receivedAtMs
        awaitingSnapshot = false
        awaitingBridge = true

        val buffered = pendingDepth.toList().sortedBy { it.finalUpdateId }
        pendingDepth.clear()
        for (event in buffered) {
            if (event.finalUpdateId < lastUpdateId) continue
            if (awaitingBridge) {
                // USD-M local-book procedure: the first diff must straddle lastUpdateId.
                if (event.firstUpdateId > lastUpdateId || event.finalUpdateId < lastUpdateId) {
                    invalidate()
                    enqueuePending(event)
                    return false
                }
                applyLevels(event)
                lastUpdateId = event.finalUpdateId
                awaitingBridge = false
                lastBookEventAtMs = max(lastBookEventAtMs, event.eventTimeMs)
                val bridgeBid = bids.firstKeyOrNull()
                val bridgeAsk = asks.firstKeyOrNull()
                if (bridgeBid == null || bridgeAsk == null || bridgeBid >= bridgeAsk) {
                    invalidate()
                    enqueuePending(event)
                    return false
                }
                midHistory.addLast(event.eventTimeMs to ((bridgeBid + bridgeAsk) / 2.0))
            } else {
                if (event.finalUpdateId <= lastUpdateId) continue
                if (event.previousFinalUpdateId != lastUpdateId) {
                    invalidate()
                    enqueuePending(event)
                    return false
                }
                applyUpdate(event)
            }
        }
        return !awaitingSnapshot && !awaitingBridge
    }

    @Synchronized
    fun onAggressorTrade(trade: OrderFlowAggressorTrade) {
        if (!trade.price.isFinite() || trade.price <= 0.0 ||
            !trade.quantity.isFinite() || trade.quantity <= 0.0 ||
            trade.eventTimeMs <= 0L
        ) return
        lastAnyEventAtMs = max(lastAnyEventAtMs, trade.eventTimeMs)
        trades.addLast(trade)
        prune(trade.eventTimeMs)
        while (trades.size > MAX_TRADES) trades.removeFirst()
    }

    @Synchronized
    fun onLiquidation(orderSide: String, averagePrice: Double, lastFillQuantity: Double, eventTimeMs: Long) {
        if ((orderSide != "BUY" && orderSide != "SELL") ||
            !averagePrice.isFinite() || averagePrice <= 0.0 ||
            !lastFillQuantity.isFinite() || lastFillQuantity <= 0.0 ||
            eventTimeMs <= 0L
        ) return
        lastAnyEventAtMs = max(lastAnyEventAtMs, eventTimeMs)
        liquidations.addLast(OrderFlowLiquidation(orderSide, averagePrice * lastFillQuantity, eventTimeMs))
        prune(eventTimeMs)
        while (liquidations.size > MAX_LIQUIDATION_SNAPSHOTS) liquidations.removeFirst()
    }

    @Synchronized
    fun metrics(nowMs: Long, maximumBookAgeMs: Long = MAX_BOOK_AGE_MS): OrderFlowMetrics? {
        if (awaitingSnapshot || awaitingBridge || bids.isEmpty() || asks.isEmpty() ||
            nowMs <= 0L || lastBookEventAtMs <= 0L
        ) return null
        val age = nowMs - lastBookEventAtMs
        if (age !in 0L..maximumBookAgeMs) return null
        val bidPrice = bids.firstKey()
        val askPrice = asks.firstKey()
        if (bidPrice <= 0.0 || askPrice <= bidPrice) return null
        val bidQty = bids[bidPrice] ?: return null
        val askQty = asks[askPrice] ?: return null
        val mid = (bidPrice + askPrice) / 2.0
        val totalQty = bidQty + askQty
        if (totalQty <= 0.0) return null

        val topBidNotional = bids.entries.take(BOOK_LEVELS).sumOf { it.key * it.value }
        val topAskNotional = asks.entries.take(BOOK_LEVELS).sumOf { it.key * it.value }
        val depthTotal = topBidNotional + topAskNotional
        val depthImbalance = if (depthTotal > 0.0)
            ((topBidNotional - topAskNotional) / depthTotal).coerceIn(-1.0, 1.0) else 0.0

        val recentOfi = ofiSamples.filter { nowMs - it.first in 0L..FLOW_WINDOW_MS }
        val ofiAbsolute = recentOfi.sumOf { abs(it.second) }
        val ofi = if (ofiAbsolute > 0.0)
            (recentOfi.sumOf { it.second } / ofiAbsolute).coerceIn(-1.0, 1.0) else 0.0

        val recentTrades = trades.filter { nowMs - it.eventTimeMs in 0L..FLOW_WINDOW_MS }
        val recentLiquidations = liquidations.filter { nowMs - it.eventTimeMs in 0L..FLOW_WINDOW_MS }
        // Force-order feed reports at most the largest liquidation snapshot per symbol per second.
        // Use last-fill quantity, not cumulative filled quantity, to avoid counting an order twice.
        val longLiquidationNotional = recentLiquidations.filter { it.orderSide == "SELL" }.sumOf { it.notional }
        val shortLiquidationNotional = recentLiquidations.filter { it.orderSide == "BUY" }.sumOf { it.notional }
        val totalLiquidationNotional = longLiquidationNotional + shortLiquidationNotional
        val liquidationSkew = if (totalLiquidationNotional > 0.0)
            ((shortLiquidationNotional - longLiquidationNotional) / totalLiquidationNotional).coerceIn(-1.0, 1.0)
        else 0.0
        val buyNotional = recentTrades.filterNot { it.buyerIsMaker }.sumOf { it.price * it.quantity }
        val sellNotional = recentTrades.filter { it.buyerIsMaker }.sumOf { it.price * it.quantity }
        val tradeNotional = buyNotional + sellNotional
        val buyRatio = if (tradeNotional > 0.0) buyNotional / tradeNotional else 0.5
        val tradePressure = if (tradeNotional > 0.0)
            ((buyNotional - sellNotional) / tradeNotional).coerceIn(-1.0, 1.0) else 0.0

        val microprice = (askPrice * bidQty + bidPrice * askQty) / totalQty
        val micropriceBias = ((microprice - mid) / mid * 100.0).takeIf { it.isFinite() } ?: 0.0
        val oldMid = midHistory.lastOrNull { nowMs - it.first >= ABSORPTION_LOOKBACK_MS }?.second
        val midChangePct = oldMid?.takeIf { it > 0.0 }?.let { (mid / it - 1.0) * 100.0 }
        val buyAbsorption = tradePressure <= -ABSORPTION_PRESSURE &&
            midChangePct != null && midChangePct >= -ABSORPTION_MAX_ADVERSE_MOVE_PCT
        val sellAbsorption = tradePressure >= ABSORPTION_PRESSURE &&
            midChangePct != null && midChangePct <= ABSORPTION_MAX_ADVERSE_MOVE_PCT

        prune(nowMs)
        return OrderFlowMetrics(
            observedAtMs = nowMs,
            bookAgeMs = age,
            bestBidPrice = bidPrice,
            bestAskPrice = askPrice,
            midPrice = mid,
            spreadPct = ((askPrice - bidPrice) / mid * 100.0).coerceAtLeast(0.0),
            depthImbalance = depthImbalance,
            orderFlowImbalance = ofi,
            takerBuyRatio = buyRatio.coerceIn(0.0, 1.0),
            signedTradePressure = tradePressure,
            micropriceBiasPct = micropriceBias,
            potentialBuyAbsorption = buyAbsorption,
            potentialSellAbsorption = sellAbsorption,
            observedLongLiquidationNotional = longLiquidationNotional,
            observedShortLiquidationNotional = shortLiquidationNotional,
            observedLiquidationSkew = liquidationSkew,
            liquidationSnapshotCount = recentLiquidations.size,
            tradeCount = recentTrades.size
        )
    }

    @Synchronized
    fun needsSnapshot(): Boolean = awaitingSnapshot

    @Synchronized
    fun lastEventAtMs(): Long = lastAnyEventAtMs

    @Synchronized
    fun isSynchronized(): Boolean = !awaitingSnapshot && !awaitingBridge

    private fun applyUpdate(update: OrderFlowDepthUpdate) {
        val oldBidPrice = bids.firstKeyOrNull()
        val oldAskPrice = asks.firstKeyOrNull()
        val oldBidQty = oldBidPrice?.let { bids[it] } ?: 0.0
        val oldAskQty = oldAskPrice?.let { asks[it] } ?: 0.0
        applyLevels(update)
        val newBidPrice = bids.firstKeyOrNull()
        val newAskPrice = asks.firstKeyOrNull()
        if (newBidPrice == null || newAskPrice == null || newBidPrice >= newAskPrice) {
            invalidate()
            return
        }
        val newBidQty = bids[newBidPrice] ?: 0.0
        val newAskQty = asks[newAskPrice] ?: 0.0
        val bidFlow = when {
            oldBidPrice == null -> newBidQty
            newBidPrice > oldBidPrice -> newBidQty
            newBidPrice == oldBidPrice -> newBidQty - oldBidQty
            else -> -oldBidQty
        }
        val askFlow = when {
            oldAskPrice == null -> -newAskQty
            newAskPrice < oldAskPrice -> -newAskQty
            newAskPrice == oldAskPrice -> oldAskQty - newAskQty
            else -> oldAskQty
        }
        ofiSamples.addLast(update.eventTimeMs to (bidFlow + askFlow))
        lastUpdateId = update.finalUpdateId
        lastBookEventAtMs = update.eventTimeMs
        val mid = (newBidPrice + newAskPrice) / 2.0
        midHistory.addLast(update.eventTimeMs to mid)
        prune(update.eventTimeMs)
    }

    private fun applyLevels(update: OrderFlowDepthUpdate) {
        update.bids.forEach { setLevel(bids, it) }
        update.asks.forEach { setLevel(asks, it) }
    }

    private fun setLevel(book: TreeMap<Double, Double>, level: OrderFlowLevel) {
        if (level.quantity == 0.0) book.remove(level.price)
        else book[level.price] = level.quantity
    }

    private fun invalidate() {
        pendingDepth.clear()
        bids.clear()
        asks.clear()
        lastUpdateId = 0L
        awaitingSnapshot = true
        awaitingBridge = true
        lastBookEventAtMs = 0L
        ofiSamples.clear()
        midHistory.clear()
    }

    private fun enqueuePending(update: OrderFlowDepthUpdate) {
        pendingDepth.addLast(update)
        while (pendingDepth.size > MAX_PENDING_DEPTH_EVENTS) pendingDepth.removeFirst()
    }

    private fun prune(nowMs: Long) {
        while (ofiSamples.isNotEmpty() && nowMs - ofiSamples.first().first > FLOW_WINDOW_MS) ofiSamples.removeFirst()
        while (trades.isNotEmpty() && nowMs - trades.first().eventTimeMs > FLOW_WINDOW_MS) trades.removeFirst()
        while (liquidations.isNotEmpty() && nowMs - liquidations.first().eventTimeMs > FLOW_WINDOW_MS) liquidations.removeFirst()
        while (midHistory.isNotEmpty() && nowMs - midHistory.first().first > MID_HISTORY_MS) midHistory.removeFirst()
    }

    private fun valid(update: OrderFlowDepthUpdate): Boolean =
        update.firstUpdateId > 0L && update.finalUpdateId >= update.firstUpdateId &&
            update.previousFinalUpdateId >= 0L && update.eventTimeMs > 0L &&
            update.bids.all(::valid) && update.asks.all(::valid)

    private fun valid(level: OrderFlowLevel): Boolean =
        level.price.isFinite() && level.price > 0.0 &&
            level.quantity.isFinite() && level.quantity >= 0.0

    private fun TreeMap<Double, Double>.firstKeyOrNull(): Double? =
        if (isEmpty()) null else firstKey()

    companion object {
        private const val BOOK_LEVELS = 10
        private const val FLOW_WINDOW_MS = 30_000L
        private const val MID_HISTORY_MS = 60_000L
        private const val ABSORPTION_LOOKBACK_MS = 10_000L
        private const val ABSORPTION_PRESSURE = 0.25
        private const val ABSORPTION_MAX_ADVERSE_MOVE_PCT = 0.03
        private const val MAX_PENDING_DEPTH_EVENTS = 2_000
        private const val MAX_TRADES = 5_000
        private const val MAX_LIQUIDATION_SNAPSHOTS = 1_000
        const val MAX_BOOK_AGE_MS = 3_000L
    }
}
