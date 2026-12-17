package com.spledtrading.app

/** Caps the paper-trade holding period to the configured short-term session. */
internal object PositionHoldPolicy {
    const val MAX_HOLD_MS = 15L * 60L * 1000L

    fun isExpired(openedAtMs: Long, nowMs: Long): Boolean =
        openedAtMs > 0L && nowMs >= openedAtMs && nowMs - openedAtMs >= MAX_HOLD_MS
}
