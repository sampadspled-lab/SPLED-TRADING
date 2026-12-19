package com.spledtrading.app

internal data class CrossAssetAssessment(
    val scoreAdjustment: Double,
    val btcReturnPct: Double?,
    val ethReturnPct: Double?,
    val relativeReturnPct: Double?,
    val summary: String
)

/** Requires seven shared close timestamps; stale/misaligned assets contribute no score. */
internal object CrossAssetIntelligence {
    fun evaluate(side: String,assetBars: List<OhlcCandle>,btcBars: List<OhlcCandle>,ethBars: List<OhlcCandle>): CrossAssetAssessment {
        if(side !in setOf("LONG","SHORT")) return CrossAssetAssessment(0.0,null,null,null,"cross-asset n/a")
        val maps=listOf(assetBars,btcBars,ethBars).map { rows ->
            rows.filter { it.closeTimeMs>0L && it.close.isFinite() && it.close>0.0 }.associate { it.closeTimeMs to it.close }
        }
        val common=maps.map { it.keys }.reduce { a,b -> a.intersect(b) }.sorted().takeLast(7)
        if(common.size<7) return CrossAssetAssessment(0.0,null,null,null,"cross-asset n/a · insufficient aligned timestamps")
        fun ret(map: Map<Long,Double>): Double? {
            val a=map[common.first()]?:return null
            val b=map[common.last()]?:return null
            return ((b/a-1.0)*100.0).takeIf { it.isFinite() }
        }
        val asset=ret(maps[0]); val btc=ret(maps[1]); val eth=ret(maps[2])
        if(asset==null || btc==null) return CrossAssetAssessment(0.0,btc,eth,null,"cross-asset n/a")
        val relative=asset-btc
        val dir=if(side=="LONG") 1.0 else -1.0
        var score=when { relative*dir>=0.08->0.75; relative*dir<=-0.08->-0.75; else->0.0 }
        if(eth!=null) {
            val broad=(btc+eth)/2.0
            if(broad*dir>=0.10) score+=0.25 else if(broad*dir<=-0.10) score-=0.25
        }
        return CrossAssetAssessment(score.coerceIn(-1.0,1.0),btc,eth,relative,
            "cross-asset BTC ${"%+.2f".format(btc)}% · ETH ${eth?.let { "%+.2f".format(it) } ?: "n/a"}% · relative ${"%+.2f".format(relative)}%")
    }
}
