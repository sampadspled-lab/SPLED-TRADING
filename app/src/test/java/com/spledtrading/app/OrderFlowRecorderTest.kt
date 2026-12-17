package com.spledtrading.app

import java.io.File
import java.nio.file.Files
import org.junit.Assert.*
import org.junit.Test

class OrderFlowRecorderTest {
    private fun metrics(at: Long) = OrderFlowMetrics(
        observedAtMs = at,
        bookAgeMs = 150L,
        bestBidPrice = 99.99,
        bestAskPrice = 100.01,
        midPrice = 100.0,
        spreadPct = 0.02,
        depthImbalance = 0.2,
        orderFlowImbalance = 0.4,
        takerBuyRatio = 0.7,
        signedTradePressure = 0.4,
        micropriceBiasPct = 0.004,
        potentialBuyAbsorption = false,
        potentialSellAbsorption = false,
        observedLongLiquidationNotional = 1_250.0,
        observedShortLiquidationNotional = 2_500.0,
        observedLiquidationSkew = 0.3333333333,
        liquidationSnapshotCount = 2,
        tradeCount = 23
    )

    @Test fun appendsCsvWithHeaderAndExecutablePriceContext() {
        val directory = Files.createTempDirectory("spled-orderflow").toFile()
        try {
            val recorder = OrderFlowRecorder(directory)
            assertTrue(recorder.append("BTCUSDT", metrics(1_767_000_000_000L)))
            assertTrue(recorder.append("BTCUSDT", metrics(1_767_000_001_000L)))
            val file = directory.listFiles()!!.single()
            val lines = file.readLines()
            assertEquals(3, lines.size)
            assertTrue(lines.first().contains("mid_price"))
            assertTrue(lines[1].contains("BTCUSDT"))
            assertTrue(lines[1].contains("100.0"))
            assertTrue(recorder.recordedBytes() > 0L)
        } finally {
            directory.deleteRecursively()
        }
    }

    @Test fun rejectsInvalidSymbolsAndStaleBookMetrics() {
        val directory = Files.createTempDirectory("spled-orderflow-invalid").toFile()
        try {
            val recorder = OrderFlowRecorder(directory)
            assertFalse(recorder.append("../BTC", metrics(1_767_000_000_000L)))
            assertFalse(recorder.append("BTCUSDT", metrics(1_767_000_000_000L).copy(bookAgeMs = 9_000L)))
            assertTrue(directory.listFiles().isNullOrEmpty())
        } finally {
            directory.deleteRecursively()
        }
    }

    @Test fun removesOldDailyFilesWhenConfiguredStorageCapIsExceeded() {
        val directory = Files.createTempDirectory("spled-orderflow-cap").toFile()
        try {
            val recorder = OrderFlowRecorder(directory, maximumBytes = 1L)
            assertTrue(recorder.append("BTCUSDT", metrics(1_704_067_200_000L)))
            val oldFile = directory.listFiles()!!.single()
            assertTrue(recorder.append("BTCUSDT", metrics(1_704_153_600_000L)))
            assertFalse(oldFile.exists())
            assertEquals(1, directory.listFiles()!!.size)
        } finally {
            directory.deleteRecursively()
        }
    }
}
