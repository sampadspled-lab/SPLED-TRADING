package com.spledtrading.app

internal data class DirectionConfirmationDecision(
    val accepted: Boolean,
    val supportingEvidence: List<String>,
    val opposingEvidence: List<String>,
    val rejectionReason: String
)

/** Requires independent confirmation and blocks strong contradictory market structure. */
internal object DirectionConfirmationPolicy {
    fun evaluate(evidence: Map<String, Boolean>): DirectionConfirmationDecision {
        val supporting = evidence.filterValues { it }.keys.sorted()
        val opposing = evidence.filterValues { !it }.keys.sorted()
        val bothHigherTimeframesOppose = "15m" in opposing && "1h" in opposing
        val accepted = !bothHigherTimeframesOppose && supporting.size >= 2 && opposing.size < 2
        val reason = when {
            bothHigherTimeframesOppose -> "15m and 1h trends both oppose direction"
            opposing.size >= 2 -> "multiple independent inputs oppose direction: ${opposing.joinToString()}"
            supporting.size < 2 -> "only ${supporting.size} independent direction confirmations; need at least 2"
            else -> "direction confirmed by ${supporting.joinToString()}"
        }
        return DirectionConfirmationDecision(accepted, supporting, opposing, reason)
    }
}
