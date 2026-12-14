# UI Glitch Audit — SPLED TRADING 3.6.5

## User-observed symptom

Screenshot showed a largely empty dark Home body, a horizontally displaced brand/status row around the vertical middle, `PAUSED` on the far right and the bottom navigation still visible.

## Root causes addressed in the Compose layout

1. The header's trailing status column rendered the full REST health response (potentially hundreds of characters) without a width constraint. In a `Row`, unweighted children are measured before the weighted title column. The long status text could consume the row width and collapse the app-title column. It is now constrained to at most 118 dp, reduced to a short status code and ellipsized. Full error/connection details remain in Settings diagnostics.
2. `AnimatedContent` wrapped a full-size `LazyColumn` without owning the remaining height in its parent `Column`. This made the content area's measurement dependent on the animation child's sizing and could produce a blank-looking page. `AnimatedContent` now has `Modifier.weight(1f).fillMaxWidth()` so the page receives the remaining Scaffold content height explicitly.
3. `running == false` was displayed as `PAUSED`, even though it only meant automatic paper execution was off. The header now distinguishes `MANUAL READY`, `FEED LIVE`, `SCANNING` and `AUTO PAPER`.

## Regression tests

`DashboardUiPolicyTest` covers manual-idle state, fresh feed state, scan/auto-paper precedence, compact REST states and the status-column width bound. Existing seven market/risk/signal test classes are retained.

## Scope and remaining checks

The screenshot itself does not prove a runtime exception or exchange connectivity issue. The code fixes address the identified layout/label defects. Android unit tests and APK assembly are required in CI. Actual device screenshots, device navigation/rotation, memory pressure and on-device network behaviour still need testing on the target handset.

## Signal availability follow-up

3.6.5 also adds per-gate scanner diagnostics; the Markets page shows named rejection reasons rather than a single generic technical-gate count.