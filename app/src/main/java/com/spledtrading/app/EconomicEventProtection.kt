package com.spledtrading.app

internal enum class EconomicEventImpact { LOW, MEDIUM, HIGH }
internal data class EconomicEventSnapshot(
    val eventId: String,val title: String,val impact: EconomicEventImpact,
    val eventAtMs: Long,val publishedAtMs: Long
)
internal data class EventProtectionDecision(
    val blockNewEntry: Boolean,val relevantEvent: EconomicEventSnapshot?,val reason: String
)

/**
 * Provider-independent event-window gate. Only events published by now are usable,
 * preventing calendar revisions from leaking into historical replay. No live provider
 * is wired to this policy yet; an absent feed is reported, not silently treated as safe.
 */
internal object EconomicEventProtection {
    const val HIGH_IMPACT_BEFORE_MS=15L*60L*1000L
    const val HIGH_IMPACT_AFTER_MS=10L*60L*1000L
    fun evaluate(nowMs: Long,events: List<EconomicEventSnapshot>): EventProtectionDecision {
        if(nowMs<=0L) return EventProtectionDecision(false,null,"calendar unavailable · event protection inactive")
        val known=events.filter { it.eventId.isNotBlank() && it.title.isNotBlank() &&
            it.eventAtMs>0L && it.publishedAtMs>0L && it.publishedAtMs<=nowMs }
        val active=known.filter { it.impact==EconomicEventImpact.HIGH &&
            nowMs>=it.eventAtMs-HIGH_IMPACT_BEFORE_MS && nowMs<=it.eventAtMs+HIGH_IMPACT_AFTER_MS }
            .minByOrNull { kotlin.math.abs(it.eventAtMs-nowMs) }
        return if(active!=null) EventProtectionDecision(true,active,"new entry paused around high-impact event: ${active.title}")
        else EventProtectionDecision(false,null,if(known.isEmpty()) "no published calendar data · protection inactive" else "no active high-impact event window")
    }
}
