package com.spledtrading.app

import java.io.BufferedWriter
import java.io.File
import java.io.FileOutputStream
import java.io.OutputStreamWriter
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Low-volume, one-second feature snapshots for later chronological research.
 * This intentionally records derived metrics, not the full raw L2 event stream.
 */
internal class OrderFlowRecorder(
    private val directory: File,
    private val maximumBytes: Long = DEFAULT_MAXIMUM_BYTES
) {
    init {
        require(maximumBytes > 0L)
    }

    @Synchronized
    fun append(symbol: String, metrics: OrderFlowMetrics): Boolean {
        if (!symbol.matches(Regex("^[A-Z0-9_]{3,30}$")) ||
            metrics.observedAtMs <= 0L || metrics.bookAgeMs !in 0L..OrderFlowIntelligence.MAX_BOOK_AGE_MS ||
            listOf(
                metrics.bestBidPrice, metrics.bestAskPrice, metrics.midPrice, metrics.spreadPct,
                metrics.depthImbalance, metrics.orderFlowImbalance, metrics.takerBuyRatio,
                metrics.signedTradePressure, metrics.micropriceBiasPct,
                metrics.observedLongLiquidationNotional, metrics.observedShortLiquidationNotional,
                metrics.observedLiquidationSkew
            ).any { !it.isFinite() } ||
            metrics.bestBidPrice <= 0.0 || metrics.bestAskPrice <= metrics.bestBidPrice ||
            metrics.midPrice <= 0.0 || metrics.tradeCount < 0
        ) return false

        if (!directory.exists() && !directory.mkdirs()) return false
        val hour = SimpleDateFormat("yyyy-MM-dd-HH", Locale.US).apply {
            timeZone = java.util.TimeZone.getTimeZone("UTC")
        }.format(Date(metrics.observedAtMs))
        val file = File(directory, "order-flow-$hour.csv")
        val needsHeader = !file.exists() || file.length() == 0L
        return try {
            BufferedWriter(OutputStreamWriter(FileOutputStream(file, true), Charsets.UTF_8)).use { writer ->
                if (needsHeader) {
                    writer.appendLine(
                        "timestamp_ms,symbol,best_bid,best_ask,mid_price,spread_pct,depth_imbalance," +
                            "ofi,taker_buy_ratio,signed_trade_pressure,microprice_bias_pct," +
                            "potential_buy_absorption,potential_sell_absorption,long_liquidation_notional," +
                            "short_liquidation_notional,liquidation_skew,liquidation_snapshot_count,trade_count,book_age_ms"
                    )
                }
                writer.appendLine(listOf(
                    metrics.observedAtMs.toString(),
                    symbol,
                    metrics.bestBidPrice.toString(),
                    metrics.bestAskPrice.toString(),
                    metrics.midPrice.toString(),
                    metrics.spreadPct.toString(),
                    metrics.depthImbalance.toString(),
                    metrics.orderFlowImbalance.toString(),
                    metrics.takerBuyRatio.toString(),
                    metrics.signedTradePressure.toString(),
                    metrics.micropriceBiasPct.toString(),
                    metrics.potentialBuyAbsorption.toString(),
                    metrics.potentialSellAbsorption.toString(),
                    metrics.observedLongLiquidationNotional.toString(),
                    metrics.observedShortLiquidationNotional.toString(),
                    metrics.observedLiquidationSkew.toString(),
                    metrics.liquidationSnapshotCount.toString(),
                    metrics.tradeCount.toString(),
                    metrics.bookAgeMs.toString()
                ).joinToString(","))
            }
            pruneOldFiles(file)
            true
        } catch (_: Exception) {
            false
        }
    }

    @Synchronized
    fun recordedBytes(): Long = directory.listFiles()
        ?.filter { it.isFile && it.name.startsWith("order-flow-") && it.name.endsWith(".csv") }
        ?.sumOf { it.length() } ?: 0L

    private fun pruneOldFiles(currentFile: File) {
        val files = directory.listFiles()
            ?.filter { it.isFile && it.name.startsWith("order-flow-") && it.name.endsWith(".csv") }
            ?.sortedBy { it.name }
            ?.toMutableList() ?: return
        var bytes = files.sumOf { it.length() }
        val iterator = files.iterator()
        while (bytes > maximumBytes && iterator.hasNext() && files.size > 1) {
            val file = iterator.next()
            if (file == currentFile) continue
            val size = file.length()
            if (file.delete()) {
                bytes -= size
                iterator.remove()
            }
        }
    }

    companion object {
        const val DEFAULT_MAXIMUM_BYTES = 100L * 1024L * 1024L
    }
}
