#!/usr/bin/env python3
"""SPLED Lab isolated V2.9 deterministic 1m entry/exit intelligence replay. Production source/APK untouched."""
import concurrent.futures as cf
import csv, hashlib, importlib.util, io, json, math, re, sys, time, urllib.error, urllib.parse, urllib.request, zipfile
from pathlib import Path
import numpy as np

BASE_PATH = Path(".github/scripts/backtest_v29_usdm_shortterm_nonml_fix.py")
spec = importlib.util.spec_from_file_location("spled_v29_base", BASE_PATH)
BASE = importlib.util.module_from_spec(spec)
spec.loader.exec_module(BASE)

ARCHIVE = "https://data.binance.vision"
START = 1788220800000   # 2026-09-01 00:00:00 UTC
END = 1796083200000     # 2026-12-01 00:00:00 UTC (91 calendar days)
WARMUP_MONTH = "2026-08"
TEST_MONTHS = ("2026-09", "2026-10", "2026-11")
BAR_1M = 60_000
BAR_15M = 900_000
TOP_UNIVERSE = 250
TOP_SCAN = 250
TOP_DISPLAY = 7
MIN_24H_QV = 1_000_000.0
MIN_ATR_PCT = 0.80
MAX_ATR_PCT = 4.50
MIN_REL_VOLUME = 1.50
MAX_CONFIRM_MINUTES = 10
MAX_HOLD_MINUTES = 60
COOLDOWN_MS = 60 * 60 * 1000
FEE_PER_SIDE_PCT = 0.075
SLIPPAGE_PER_SIDE_PCT = 0.05
STRUCTURE_BUFFER_ATR_1M = 0.12
MIN_ENTRY_CONFIDENCE = 75.0
MAX_ENTRY_CHASE_ATR = 0.75
MIN_MONTHLY_1M_COVERAGE_PCT = 99.0
REJECTION_COUNTS = {}
ROOT = Path(".")
OUT = ROOT / "results"
OUT.mkdir(exist_ok=True)

def get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "SPLED-V2.9-1m-precision-replay/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()

def fetch_1m_month(symbol, month):
    url = f"{ARCHIVE}/data/futures/um/monthly/klines/{symbol}/1m/{symbol}-1m-{month}.zip"
    try:
        blob = get(url, timeout=90)
        checksum = get(url + ".CHECKSUM", timeout=45).decode("utf-8", "replace").strip().split()
        digest = hashlib.sha256(blob).hexdigest().lower()
        if not checksum or digest != checksum[0].lower():
            raise RuntimeError("1m ZIP checksum mismatch or missing")
        rows = BASE.parse_zip(blob)
        return rows, True
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return np.empty((0, 7), dtype=np.float64), False
        raise

def dedupe_rows(rows):
    if not len(rows):
        return np.empty((0, 7), dtype=np.float64)
    rows = rows[np.argsort(rows[:, 0])]
    return rows[np.concatenate(([True], np.diff(rows[:, 0]) > 0))]

def aggregate_1m_to_15m(rows):
    """Aggregate only complete, contiguous 15-candle groups; never synthesize missing candles."""
    if len(rows) < 15:
        return np.empty((0, 7), dtype=np.float64)
    rows = dedupe_rows(rows)
    ts = rows[:, 0].astype(np.int64)
    buckets = (ts // BAR_15M) * BAR_15M
    unique, first, counts = np.unique(buckets, return_index=True, return_counts=True)
    out = []
    for bucket, start, count in zip(unique, first, counts):
        if count != 15:
            continue
        part = rows[start:start + 15]
        expected = bucket + np.arange(15, dtype=np.int64) * BAR_1M
        if not np.array_equal(part[:, 0].astype(np.int64), expected):
            continue
        out.append((
            float(bucket), float(part[0, 1]), float(np.max(part[:, 2])),
            float(np.min(part[:, 3])), float(part[-1, 4]),
            float(np.sum(part[:, 5])), float(np.sum(part[:, 6]))
        ))
    return np.asarray(out, dtype=np.float64).reshape((-1, 7))

def atr_1m(rows, end_index, period=14):
    if end_index < period:
        return None
    total = 0.0
    for index in range(end_index - period + 1, end_index + 1):
        high = float(rows[index, 2])
        low = float(rows[index, 3])
        previous_close = float(rows[index - 1, 4])
        total += max(high - low, abs(high - previous_close), abs(low - previous_close))
    value = total / period
    return value if math.isfinite(value) and value > 0 else None

def confirmed_structure(rows15, index, reference):
    recent = rows15[max(0, index - 63):index + 1]
    pivot_highs, pivot_lows = BASE.confirmed_pivot_levels(recent, half=2)
    supports = sorted((value for value in pivot_lows if value < reference), reverse=True)
    resistances = sorted(value for value in pivot_highs if value > reference)
    # Fall back to prior completed range extremes only if no confirmed pivot exists.
    prior = rows15[max(0, index - 12):index]
    if not supports and len(prior):
        support = float(np.min(prior[:, 3]))
    else:
        support = supports[0] if supports else None
    if not resistances and len(prior):
        resistance = float(np.max(prior[:, 2]))
    else:
        resistance = resistances[0] if resistances else None
    return support, resistance, pivot_highs, pivot_lows

def detect_1m_confirmation(rows1, start_index, side, support, resistance):
    """Wait up to 10 closed 1m bars for a sweep/reclaim or a 5-bar range break."""
    end_index = min(len(rows1), start_index + MAX_CONFIRM_MINUTES)
    sweep_index = None
    sweep_extreme = None
    for index in range(start_index, end_index):
        if index < 5:
            continue
        # Missing minutes invalidate the confirmation pattern; never treat a gap as a 1m bar.
        expected_start = rows1[index - 5:index + 1, 0].astype(np.int64)
        if len(expected_start) != 6 or not np.all(np.diff(expected_start) == BAR_1M):
            continue
        high = float(rows1[index, 2])
        low = float(rows1[index, 3])
        close = float(rows1[index, 4])
        previous = rows1[index - 5:index]
        if side == "LONG":
            if support is not None and low < support:
                if sweep_index is None:
                    sweep_index = index
                    sweep_extreme = low
                else:
                    sweep_extreme = min(float(sweep_extreme), low)
            # Reclaim must close on a later 1m candle than the sweep candle.
            if sweep_index is not None and index > sweep_index and close > float(support):
                return {
                    "entry_index": index, "setup": "FALSE_BREAK_RECLAIM",
                    "structural_extreme": float(sweep_extreme), "support_resistance": float(support)
                }
            micro_high = float(np.max(previous[:, 2]))
            if close > micro_high and float(rows1[index - 1, 4]) <= micro_high:
                micro_low = float(np.min(rows1[max(start_index, index - 5):index + 1, 3]))
                return {
                    "entry_index": index, "setup": "CONTINUATION_BREAK",
                    "structural_extreme": micro_low, "support_resistance": micro_high
                }
        else:
            if resistance is not None and high > resistance:
                if sweep_index is None:
                    sweep_index = index
                    sweep_extreme = high
                else:
                    sweep_extreme = max(float(sweep_extreme), high)
            if sweep_index is not None and index > sweep_index and close < float(resistance):
                return {
                    "entry_index": index, "setup": "FALSE_BREAK_RECLAIM",
                    "structural_extreme": float(sweep_extreme), "support_resistance": float(resistance)
                }
            micro_low = float(np.min(previous[:, 3]))
            if close < micro_low and float(rows1[index - 1, 4]) >= micro_low:
                micro_high = float(np.max(rows1[max(start_index, index - 5):index + 1, 2]))
                return {
                    "entry_index": index, "setup": "CONTINUATION_BREAK",
                    "structural_extreme": micro_high, "support_resistance": micro_low
                }
    return None

def apply_costs_and_score(rows1, entry_index, entry_reference, side, target, stop,
                          future_start_index, setup, signal, intelligence=None):
    """Replay an executable fill and 60 contiguous 1m bars with gap-aware exits."""
    if not all(math.isfinite(float(x)) and float(x) > 0 for x in (entry_reference, target, stop)):
        return None
    if side == "LONG":
        entry_fill = entry_reference * (1.0 + SLIPPAGE_PER_SIDE_PCT / 100.0)
        stop_distance = (entry_fill / stop - 1.0) * 100.0
        target_distance = (target / entry_fill - 1.0) * 100.0
        if not (stop < entry_fill < target):
            return None
    else:
        entry_fill = entry_reference * (1.0 - SLIPPAGE_PER_SIDE_PCT / 100.0)
        stop_distance = (stop / entry_fill - 1.0) * 100.0
        target_distance = (entry_fill / target - 1.0) * 100.0
        if not (target < entry_fill < stop):
            return None
    if stop_distance <= 0 or target_distance <= 0:
        return None

    bars = rows1[future_start_index:future_start_index + MAX_HOLD_MINUTES]
    if len(bars) != MAX_HOLD_MINUTES:
        return None
    timestamps = bars[:, 0].astype(np.int64)
    if not np.all(np.diff(timestamps) == BAR_1M):
        return None

    outcome = "TIME_EXIT"
    exit_reference = float(bars[-1, 4])
    event_bar = 0
    ambiguous = False
    target_first = stop_first = False
    for bar_number, bar in enumerate(bars, 1):
        open_price = float(bar[1])
        high, low = float(bar[2]), float(bar[3])
        target_hit = high >= target if side == "LONG" else low <= target
        stop_hit = low <= stop if side == "LONG" else high >= stop
        # OHLC gives a reliable first event when the bar opens beyond one
        # barrier. In that case use the opening price for a stop gap; limit
        # targets are conservatively filled at the target, not the better open.
        stop_gap = open_price <= stop if side == "LONG" else open_price >= stop
        target_gap = open_price >= target if side == "LONG" else open_price <= target
        if stop_gap:
            outcome = "STOP_GAP"
            exit_reference = open_price
            event_bar = bar_number
            stop_first = True
            break
        if target_gap:
            outcome = "TARGET_GAP"
            exit_reference = target
            event_bar = bar_number
            target_first = True
            break
        if target_hit and stop_hit:
            outcome = "SAME_1M_BAR_STOP"
            exit_reference = stop
            event_bar = bar_number
            ambiguous = True
            stop_first = True
            break
        if stop_hit:
            outcome = "STOP_FIRST"
            exit_reference = stop
            event_bar = bar_number
            stop_first = True
            break
        if target_hit:
            outcome = "TARGET_FIRST"
            exit_reference = target
            event_bar = bar_number
            target_first = True
            break

    if side == "LONG":
        exit_fill = exit_reference * (1.0 - SLIPPAGE_PER_SIDE_PCT / 100.0)
        gross_pct = (exit_fill / entry_fill - 1.0) * 100.0
    else:
        exit_fill = exit_reference * (1.0 + SLIPPAGE_PER_SIDE_PCT / 100.0)
        gross_pct = (entry_fill / exit_fill - 1.0) * 100.0

    # For triggered exits, only completed bars before the exit candle plus
    # the known exit price are used. This avoids attributing later same-minute
    # extremes to a position that may already have closed.
    if event_bar:
        prior_bars = bars[:event_bar - 1]
        known_lows = prior_bars[:, 3].tolist() if len(prior_bars) else []
        known_highs = prior_bars[:, 2].tolist() if len(prior_bars) else []
        known_lows.append(exit_reference)
        known_highs.append(exit_reference)
    else:
        # At a 60m time-exit the position remained open through the final bar.
        known_lows = bars[:, 3].tolist()
        known_highs = bars[:, 2].tolist()
    if side == "LONG":
        mae = max(0.0, (entry_fill - min(known_lows)) / entry_fill * 100.0)
        mfe = max(0.0, (max(known_highs) - entry_fill) / entry_fill * 100.0)
    else:
        mae = max(0.0, (max(known_highs) - entry_fill) / entry_fill * 100.0)
        mfe = max(0.0, (entry_fill - min(known_lows)) / entry_fill * 100.0)

    fee_exit = FEE_PER_SIDE_PCT * (exit_fill / entry_fill)
    net_pct = gross_pct - FEE_PER_SIDE_PCT - fee_exit

    def touched(window, pct=0.30):
        if not len(window):
            return False
        if side == "LONG":
            return bool(np.any(window[:, 2] >= entry_fill * (1.0 + pct / 100.0)))
        return bool(np.any(window[:, 3] <= entry_fill * (1.0 - pct / 100.0)))

    # A favourable touch must occur strictly before the exit candle. If the
    # target itself is the exit and is at least +0.30% away, that target fill
    # proves the threshold was reached before the position exited.
    prior_to_exit = bars[:event_bar - 1] if event_bar else bars[:-1]
    touch_before_exit = touched(prior_to_exit)
    if target_first and target_distance >= 0.30 - 1e-9:
        touch_before_exit = True

    return {
        "time": int(signal["time"]),
        "entry_time": int(rows1[future_start_index, 0]),
        "symbol": signal["symbol"], "side": side, "setup": setup,
        "score": float(signal["score"]), "votes": int(signal["votes"]),
        "entry_confidence": float(intelligence["confidence"]) if intelligence else None,
        "trend_alignment_count": int(intelligence["trend_alignment_count"]) if intelligence else None,
        "momentum_1m_atr": float(intelligence["momentum_atr"]) if intelligence else None,
        "candle_quality": float(intelligence["candle_quality"]) if intelligence else None,
        "volume_ratio_1m": float(intelligence["volume_ratio_1m"]) if intelligence else None,
        "btc_alignment": intelligence["btc_alignment"] if intelligence else None,
        "target_source": intelligence["target_source"] if intelligence else signal.get("target_source"),
        "target_obstacle_price": intelligence.get("target_obstacle_price") if intelligence else None,
        "entry_gap_atr": intelligence.get("entry_gap_atr") if intelligence else None,
        "atr_15m_pct": float(signal["atr_pct"]),
        "relative_volume_15m": float(signal["volume_ratio"]),
        "rsi_15m": float(signal["rsi"]), "btc_regime": signal.get("btc_trend", "UNKNOWN"),
        "entry_reference": float(entry_reference), "entry_fill": float(entry_fill),
        "dynamic_target": float(target), "dynamic_stop": float(stop),
        "target_distance_pct": round(target_distance, 5),
        "stop_distance_pct": round(stop_distance, 5),
        "outcome": outcome, "exit_reference": float(exit_reference), "exit_fill": float(exit_fill),
        "target_first": int(target_first), "stop_first": int(stop_first),
        "same_1m_bar_ambiguous": int(ambiguous),
        "touch_0.30_1m": int(touched(bars[:1])),
        "touch_0.30_5m": int(touched(bars[:5])),
        "touch_0.30_15m": int(touched(bars[:15])),
        "touch_0.30_30m": int(touched(bars[:30])),
        "touch_0.30_60m": int(touched(bars)),
        "touch_0.30_before_exit": int(touch_before_exit),
        "mae_60m_pct": round(mae, 5), "mfe_60m_pct": round(mfe, 5),
        "gross_pct": round(gross_pct, 6),
        "fee_round_trip_pct": round(FEE_PER_SIDE_PCT + fee_exit, 6),
        "net_pct": round(net_pct, 6),
        "exit_minutes": int(event_bar if event_bar else MAX_HOLD_MINUTES),
    }

def cooldown_filter(trades):
    chosen = []
    last_by_symbol = {}
    for trade in sorted(trades, key=lambda row: (row["entry_time"], row["symbol"])):
        previous = last_by_symbol.get(trade["symbol"])
        if previous is None or int(trade["entry_time"]) - previous >= COOLDOWN_MS:
            chosen.append(trade)
            last_by_symbol[trade["symbol"]] = int(trade["entry_time"])
    return chosen

def summarize(trades):
    n = len(trades)
    if not n:
        return {"trades": 0}
    def pct(key):
        return round(100.0 * sum(int(row[key]) for row in trades) / n, 2)
    nets = [float(row["net_pct"]) for row in trades]
    gains = sum(value for value in nets if value > 0)
    losses = -sum(value for value in nets if value < 0)
    return {
        "trades": n,
        "target_first_pct": pct("target_first"),
        "stop_first_pct": pct("stop_first"),
        "same_1m_bar_ambiguous_pct": pct("same_1m_bar_ambiguous"),
        "touch_0.30_1m_gross_pct": pct("touch_0.30_1m"),
        "touch_0.30_5m_gross_pct": pct("touch_0.30_5m"),
        "touch_0.30_15m_gross_pct": pct("touch_0.30_15m"),
        "touch_0.30_30m_gross_pct": pct("touch_0.30_30m"),
        "touch_0.30_60m_gross_pct": pct("touch_0.30_60m"),
        "touch_0.30_before_exit_pct": pct("touch_0.30_before_exit"),
        "net_positive_pct": round(100.0 * sum(value > 0 for value in nets) / n, 2),
        "mean_net_per_trade_pct": round(sum(nets) / n, 4),
        "median_net_per_trade_pct": round(float(np.median(nets)), 4),
        "profit_factor": round(gains / losses, 3) if losses > 0 else None,
        "average_entry_confidence": round(float(np.mean([row["entry_confidence"] for row in trades if row.get("entry_confidence") is not None])), 2) if any(row.get("entry_confidence") is not None for row in trades) else None,
        "average_target_distance_pct": round(sum(row["target_distance_pct"] for row in trades) / n, 4),
        "average_stop_distance_pct": round(sum(row["stop_distance_pct"] for row in trades) / n, 4),
        "median_stop_distance_pct": round(float(np.median([row["stop_distance_pct"] for row in trades])), 4),
        "p90_stop_distance_pct": round(float(np.percentile([row["stop_distance_pct"] for row in trades], 90)), 4),
        "max_stop_distance_pct": round(max(row["stop_distance_pct"] for row in trades), 4),
        "median_MAE_60m_pct": round(float(np.median([row["mae_60m_pct"] for row in trades])), 4),
        "median_MFE_60m_pct": round(float(np.median([row["mfe_60m_pct"] for row in trades])), 4),
    }

def rejected_trade(cohort, reason):
    key = f"{cohort}:{reason}"
    REJECTION_COUNTS[key] = REJECTION_COUNTS.get(key, 0) + 1
    return None

def cap_target_before_obstacle(entry, side, original_target, obstacle, atr1m, atr15):
    """Keep a target on the near side of the nearest confirmed opposing structure."""
    buffer = max(0.12 * float(atr1m), 0.02 * float(atr15))
    target = float(original_target)
    if obstacle is None:
        return target, "V2.9_DYNAMIC_PROJECTION", None
    obstacle_price, obstacle_source = float(obstacle[0]), str(obstacle[1])
    if side == "LONG":
        if obstacle_price <= entry:
            return None, "BLOCKED_STRUCTURE", obstacle_price
        safe_level = obstacle_price - buffer
        if target >= safe_level:
            target = safe_level
            source = f"BEFORE_{obstacle_source}"
        else:
            source = "V2.9_TARGET_BEFORE_STRUCTURE"
    else:
        if obstacle_price >= entry:
            return None, "BLOCKED_STRUCTURE", obstacle_price
        safe_level = obstacle_price + buffer
        if target <= safe_level:
            target = safe_level
            source = f"BEFORE_{obstacle_source}"
        else:
            source = "V2.9_TARGET_BEFORE_STRUCTURE"
    if side == "LONG" and target <= entry:
        return None, source, obstacle_price
    if side == "SHORT" and target >= entry:
        return None, source, obstacle_price
    return target, source, obstacle_price


def nearest_opposing_structure(rows15, i15, rows1, confirmation_index, entry, side):
    """Collect only pivots confirmed by the signal/confirmation close; no future bars."""
    _, _, pivot_highs_15m, pivot_lows_15m = confirmed_structure(
        rows15, i15, float(entry)
    )
    levels = []
    levels.extend((float(value), "15M_SWING") for value in pivot_highs_15m)
    levels.extend((float(value), "15M_SWING") for value in pivot_lows_15m)

    timestamp = int(rows15[i15, 0])
    for bucket_ms, slots, source in (
        (3_600_000, 4, "1H_SWING"),
        (14_400_000, 16, "4H_SWING"),
    ):
        indices = BASE.close_indices(i15, timestamp, bucket_ms, slots, 80)
        if indices and indices[0] >= 0:
            candle_set = rows15[indices]
            highs, lows = BASE.confirmed_pivot_levels(candle_set, half=2)
            levels.extend((float(value), source) for value in highs)
            levels.extend((float(value), source) for value in lows)

    local_start = max(0, confirmation_index - 120)
    local_1m = rows1[local_start:confirmation_index + 1]
    if len(local_1m) >= 5:
        highs_1m, lows_1m = BASE.confirmed_pivot_levels(local_1m, half=2)
        levels.extend((float(value), "1M_SWING") for value in highs_1m)
        levels.extend((float(value), "1M_SWING") for value in lows_1m)

    if side == "LONG":
        opposing = [item for item in levels if item[0] > float(entry)]
        return min(opposing, key=lambda item: item[0]) if opposing else None
    opposing = [item for item in levels if item[0] < float(entry)]
    return max(opposing, key=lambda item: item[0]) if opposing else None


def calculate_entry_intelligence(rows15, i15, rows1, confirmation_index,
                                 entry_reference, side, signal, setup, target, stop):
    """A deterministic conviction score; it is not a claim of guaranteed probability."""
    atr_value = atr_1m(rows1, confirmation_index)
    if atr_value is None:
        return None
    direction = 1.0 if side == "LONG" else -1.0
    candle = rows1[confirmation_index]
    high, low, close = float(candle[2]), float(candle[3]), float(candle[4])
    candle_range = max(high - low, 1e-12)
    candle_quality = (
        (close - low) / candle_range if side == "LONG"
        else (high - close) / candle_range
    )

    momentum_start = max(0, confirmation_index - 5)
    prior_close = float(rows1[momentum_start, 4])
    momentum_atr = direction * (close - prior_close) / atr_value

    volume_start = max(0, confirmation_index - 22)
    recent_volume = rows1[max(volume_start, confirmation_index - 2):confirmation_index + 1, 5]
    prior_volume = rows1[volume_start:max(volume_start, confirmation_index - 2), 5]
    if len(recent_volume) < 1 or len(prior_volume) < 5:
        return None
    average_prior_volume = float(np.mean(prior_volume))
    volume_ratio_1m = float(np.mean(recent_volume)) / max(average_prior_volume, 1e-12)

    closes_15m = rows15[max(0, i15 - 59):i15 + 1, 4].tolist()
    if len(closes_15m) < 21:
        return None
    fast_15m, slow_15m = BASE.ema(closes_15m, 9), BASE.ema(closes_15m, 21)
    bull_15m, bear_15m = fast_15m > slow_15m, fast_15m < slow_15m
    hourly_indices = BASE.close_indices(i15, int(rows15[i15, 0]), 3_600_000, 4, 80)
    four_hour_indices = BASE.close_indices(i15, int(rows15[i15, 0]), 14_400_000, 16, 80)
    if not hourly_indices or not four_hour_indices or hourly_indices[0] < 0 or four_hour_indices[0] < 0:
        return None
    closes_1h = rows15[hourly_indices, 4].tolist()
    closes_4h = rows15[four_hour_indices, 4].tolist()
    if len(closes_1h) < 21 or len(closes_4h) < 21:
        return None
    fast_1h, slow_1h = BASE.ema(closes_1h, 9), BASE.ema(closes_1h, 21)
    fast_4h, slow_4h = BASE.ema(closes_4h, 9), BASE.ema(closes_4h, 21)
    bull_1h, bear_1h = fast_1h > slow_1h, fast_1h < slow_1h
    bull_4h, bear_4h = fast_4h > slow_4h, fast_4h < slow_4h

    aligned = [
        bull_15m if side == "LONG" else bear_15m,
        bull_1h if side == "LONG" else bear_1h,
        bull_4h if side == "LONG" else bear_4h,
    ]
    alignment_count = sum(bool(value) for value in aligned)
    btc_regime = signal.get("btc_trend", "UNKNOWN")
    btc_aligned = (
        (side == "LONG" and btc_regime == "BULL")
        or (side == "SHORT" and btc_regime == "BEAR")
    )
    btc_opposed = (
        (side == "LONG" and btc_regime == "BEAR")
        or (side == "SHORT" and btc_regime == "BULL")
    )

    target_distance = abs(float(target) - float(entry_reference))
    stop_distance = abs(float(entry_reference) - float(stop))
    runway_atr = target_distance / max(atr_value, 1e-12)
    reward_risk = target_distance / max(stop_distance, 1e-12)

    trend_points = alignment_count / 3.0 * 30.0
    momentum_points = max(0.0, min(1.0, (momentum_atr + 0.10) / 1.10)) * 20.0
    candle_points = max(0.0, min(1.0, (candle_quality - 0.35) / 0.65)) * 10.0
    volume_points = max(0.0, min(1.0, (volume_ratio_1m - 0.80) / 2.20)) * 10.0
    base_score = max(0.0, min(1.0, (float(signal["score"]) - 55.0) / 44.0)) * 10.0
    btc_points = 5.0 if btc_aligned else (0.0 if btc_opposed else 2.5)
    setup_points = 5.0 if setup == "FALSE_BREAK_RECLAIM" else 3.0
    runway_points = max(0.0, min(1.0, runway_atr / 4.0)) * 5.0
    reward_risk_points = max(0.0, min(1.0, reward_risk / 2.0)) * 5.0
    confidence = round(
        trend_points + momentum_points + candle_points + volume_points
        + base_score + btc_points + setup_points + runway_points
        + reward_risk_points, 2
    )
    return {
        "confidence": confidence,
        "trend_alignment_count": int(alignment_count),
        "momentum_atr": round(float(momentum_atr), 4),
        "candle_quality": round(float(candle_quality), 4),
        "volume_ratio_1m": round(float(volume_ratio_1m), 4),
        "btc_alignment": "ALIGNED" if btc_aligned else ("OPPOSED" if btc_opposed else "NEUTRAL"),
        "runway_atr": round(float(runway_atr), 4),
        "reward_risk": round(float(reward_risk), 4),
        "target_source": signal.get("target_source", "V2.9_DYNAMIC"),
    }


def build_trade(signal, rows15, i15, rows1, baseline=False):
    """Compare V2.9 execution with a structure-aware, high-conviction 1m entry."""
    cohort = "baseline" if baseline else "hybrid"
    side = signal["side"]
    decision_time = int(signal["time"]) + BAR_15M
    first_future_1m = int(np.searchsorted(rows1[:, 0].astype(np.int64), decision_time))
    if first_future_1m >= len(rows1) or int(rows1[first_future_1m, 0]) != decision_time:
        return rejected_trade(cohort, "missing_first_future_1m")

    target = float(signal["target"])
    if baseline:
        execution_index = first_future_1m
        entry_reference = float(rows1[execution_index, 1])
        stop = float(signal["stop"])
        trade = apply_costs_and_score(
            rows1, execution_index, entry_reference, side, target, stop,
            execution_index, "BASELINE_15M_SIGNAL_NEXT_1M_OPEN", signal
        )
        if trade is None:
            return rejected_trade(cohort, "invalid_levels_or_incomplete_60m")
        return trade

    support, resistance, _, _ = confirmed_structure(rows15, i15, float(signal["entry"]))
    confirmation = detect_1m_confirmation(rows1, first_future_1m, side, support, resistance)
    if confirmation is None:
        return rejected_trade(cohort, "no_1m_confirmation_within_10m")

    confirmation_index = int(confirmation["entry_index"])
    wait_times = rows1[first_future_1m:confirmation_index + 1, 0].astype(np.int64)
    if len(wait_times) != confirmation_index - first_future_1m + 1 or (
        len(wait_times) > 1 and not np.all(np.diff(wait_times) == BAR_1M)
    ):
        return rejected_trade(cohort, "data_gap_before_confirmation")

    execution_index = confirmation_index + 1
    if execution_index >= len(rows1):
        return rejected_trade(cohort, "missing_next_1m_execution_bar")
    if int(rows1[execution_index, 0]) != int(rows1[confirmation_index, 0]) + BAR_1M:
        return rejected_trade(cohort, "data_gap_at_execution")

    entry_reference = float(rows1[execution_index, 1])
    atr_at_confirmation = atr_1m(rows1, confirmation_index)
    if atr_at_confirmation is None:
        return rejected_trade(cohort, "insufficient_1m_atr_history")
    structural_buffer = atr_at_confirmation * STRUCTURE_BUFFER_ATR_1M
    structural_extreme = float(confirmation["structural_extreme"])
    stop = (
        structural_extreme - structural_buffer if side == "LONG"
        else structural_extreme + structural_buffer
    )

    # Reject entries that chase a confirmation candle or open after the move has reversed.
    direction = 1.0 if side == "LONG" else -1.0
    confirmation_close = float(rows1[confirmation_index, 4])
    entry_gap_atr = direction * (entry_reference - confirmation_close) / atr_at_confirmation
    if entry_gap_atr > MAX_ENTRY_CHASE_ATR:
        return rejected_trade(cohort, "entry_chased_after_confirmation")
    if entry_gap_atr < -0.60:
        return rejected_trade(cohort, "confirmation_follow_through_lost")
    if side == "LONG" and not stop < entry_reference:
        return rejected_trade(cohort, "structure_stop_crossed_before_entry")
    if side == "SHORT" and not stop > entry_reference:
        return rejected_trade(cohort, "structure_stop_crossed_before_entry")

    obstacle = nearest_opposing_structure(
        rows15, i15, rows1, confirmation_index, entry_reference, side
    )
    target, target_source, obstacle_price = cap_target_before_obstacle(
        entry_reference, side, float(signal["target"]), obstacle,
        atr_at_confirmation, float(signal["entry"]) * float(signal["atr_pct"]) / 100.0
    )
    if target is None:
        return rejected_trade(cohort, "opposing_structure_blocks_target")

    if side == "LONG" and not (stop < entry_reference < target):
        return rejected_trade(cohort, "target_or_stop_invalid_at_actual_entry")
    if side == "SHORT" and not (target < entry_reference < stop):
        return rejected_trade(cohort, "target_or_stop_invalid_at_actual_entry")

    intelligence = calculate_entry_intelligence(
        rows15, i15, rows1, confirmation_index, entry_reference,
        side, signal, confirmation["setup"], target, stop
    )
    if intelligence is None:
        return rejected_trade(cohort, "insufficient_entry_intelligence_history")
    if intelligence["trend_alignment_count"] < 2:
        return rejected_trade(cohort, "higher_timeframe_trend_not_aligned")
    if intelligence["momentum_atr"] <= 0.0:
        return rejected_trade(cohort, "one_minute_momentum_not_directional")
    if intelligence["candle_quality"] < 0.50:
        return rejected_trade(cohort, "weak_confirmation_candle")
    # Do not accept a target whose modeled execution cannot clear fees and slippage.
    if side == "LONG":
        modeled_entry = entry_reference * (1.0 + SLIPPAGE_PER_SIDE_PCT / 100.0)
        modeled_exit = target * (1.0 - SLIPPAGE_PER_SIDE_PCT / 100.0)
        modeled_gross = (modeled_exit / modeled_entry - 1.0) * 100.0
    else:
        modeled_entry = entry_reference * (1.0 - SLIPPAGE_PER_SIDE_PCT / 100.0)
        modeled_exit = target * (1.0 + SLIPPAGE_PER_SIDE_PCT / 100.0)
        modeled_gross = (modeled_entry / modeled_exit - 1.0) * 100.0
    modeled_net = (
        modeled_gross - FEE_PER_SIDE_PCT
        - FEE_PER_SIDE_PCT * (modeled_exit / modeled_entry)
    )
    if modeled_net <= 0.0:
        return rejected_trade(cohort, "target_does_not_clear_modeled_costs")

    intelligence["target_source"] = target_source
    intelligence["target_obstacle_price"] = (
        float(obstacle_price) if obstacle_price is not None else None
    )
    intelligence["entry_gap_atr"] = round(float(entry_gap_atr), 4)
    trade = apply_costs_and_score(
        rows1, execution_index, entry_reference, side, target, stop,
        execution_index, confirmation["setup"], signal, intelligence
    )
    if trade is None:
        return rejected_trade(cohort, "invalid_levels_or_incomplete_60m")
    return trade
def self_test():
    # 15 x 1m aggregate must preserve first open, extrema, last close and summed volume.
    sample = []
    # Align synthetic data to a 15m bucket boundary; aggregation intentionally rejects partial buckets.
    start = (1_700_000_000_000 // BAR_15M) * BAR_15M
    for index in range(15):
        sample.append([start + index * BAR_1M, 100 + index, 102 + index, 99 + index,
                       101 + index, 2, 200])
    agg = aggregate_1m_to_15m(np.asarray(sample, dtype=np.float64))
    assert len(agg) == 1 and agg[0, 1] == 100 and agg[0, 2] == 116
    assert agg[0, 3] == 99 and agg[0, 4] == 115 and agg[0, 5] == 30
    # A sweep candle alone is not enough; reclaim must be a later closed 1m candle.
    bars = np.asarray([
        [start + i * BAR_1M, 100, 101, 99, 100, 1, 100] for i in range(20)
    ], dtype=np.float64)
    bars[5, 3] = 98.5
    bars[5, 4] = 99.0
    bars[6, 4] = 100.2
    result = detect_1m_confirmation(bars, 5, "LONG", 99.5, 105.0)
    assert result is not None and result["setup"] == "FALSE_BREAK_RECLAIM" and result["entry_index"] == 6
    # Same-candle dip-and-close above support must not be treated as a confirmed reclaim.
    bars2 = bars.copy()
    bars2[6, 4] = 99.0
    bars2[7:, 4] = 99.0
    result2 = detect_1m_confirmation(bars2, 5, "LONG", 99.5, 105.0)
    assert result2 is None or result2["setup"] != "FALSE_BREAK_RECLAIM"
    # There must be no fixed stop-width cap or target-distance floor.
    flat_rows = np.asarray([
        [start + i * BAR_1M, 100.0, 100.10, 99.90, 100.0, 1.0, 100.0]
        for i in range(60)
    ], dtype=np.float64)
    test_signal = {
        "time": start, "symbol": "TESTUSDT", "side": "LONG", "score": 80.0,
        "votes": 5, "atr_pct": 1.5, "volume_ratio": 2.0, "rsi": 55.0,
        "btc_trend": "SIDEWAYS"
    }
    unrestricted = apply_costs_and_score(
        flat_rows, 0, 100.0, "LONG", 100.30, 98.30, 0, "TEST_NO_CAP", test_signal
    )
    assert unrestricted is not None
    assert unrestricted["stop_distance_pct"] > 1.2
    assert unrestricted["target_distance_pct"] < 0.5
    assert unrestricted["entry_time"] == int(flat_rows[0, 0])
    # A stop gap must fill at the adverse opening price, not at the stale stop.
    gap_stop = flat_rows.copy()
    gap_stop[1, 1:5] = [98.0, 98.3, 97.9, 98.1]
    stopped = apply_costs_and_score(
        gap_stop, 0, 100.0, "LONG", 100.30, 98.30, 0, "GAP_STOP_TEST", test_signal
    )
    assert stopped is not None and stopped["outcome"] == "STOP_GAP"
    assert abs(stopped["exit_reference"] - 98.0) < 1e-9
    # A target gap is resolved at the target limit (conservative), before later lows.
    gap_target = flat_rows.copy()
    gap_target[1, 1:5] = [100.5, 100.6, 100.4, 100.5]
    targeted = apply_costs_and_score(
        gap_target, 0, 100.0, "LONG", 100.30, 98.30, 0, "GAP_TARGET_TEST", test_signal
    )
    assert targeted is not None and targeted["outcome"] == "TARGET_GAP"
    assert abs(targeted["exit_reference"] - 100.30) < 1e-9
    long_target, _, _ = cap_target_before_obstacle(100.0, "LONG", 110.0, (105.0, "TEST_RESISTANCE"), 1.0, 2.0)
    assert abs(long_target - 104.88) < 1e-9
    short_target, _, _ = cap_target_before_obstacle(100.0, "SHORT", 90.0, (95.0, "TEST_SUPPORT"), 1.0, 2.0)
    assert abs(short_target - 95.12) < 1e-9
    unchanged, _, _ = cap_target_before_obstacle(100.0, "LONG", 103.0, (105.0, "TEST_RESISTANCE"), 1.0, 2.0)
    assert abs(unchanged - 103.0) < 1e-9
    print("SELF-TEST PASS: aggregation, later-candle reclaim, unrestricted structure distances, next-open timing, gap-aware fills, obstacle-capped dynamic targets.")

def month_name(timestamp):
    import datetime
    return datetime.datetime.fromtimestamp(timestamp / 1000, datetime.timezone.utc).strftime("%Y-%m")

def main():
    self_test()
    symbols = BASE.symbols_from_bucket()
    print(f"Discovered {len(symbols)} current USD-M archive symbol folders.", flush=True)
    warmup = {}
    failures_warm = []
    with cf.ThreadPoolExecutor(max_workers=24) as executor:
        futures = {executor.submit(BASE.fetch_month, symbol, WARMUP_MONTH): symbol for symbol in symbols}
        for future in cf.as_completed(futures):
            symbol = futures[future]
            try:
                data, checksum_ok = future.result()
                if len(data) >= 1120:
                    quote_volume = float(np.sum(data[-96:, 6]))
                    if quote_volume >= MIN_24H_QV:
                        warmup[symbol] = (data, quote_volume, checksum_ok)
            except Exception as error:
                failures_warm.append((symbol, str(error)[:160]))
    ranked_universe = sorted(warmup.items(), key=lambda item: item[1][1], reverse=True)
    selected = [symbol for symbol, _ in ranked_universe[:TOP_UNIVERSE]]
    if "BTCUSDT" not in selected and "BTCUSDT" in warmup:
        selected.append("BTCUSDT")
    if len(selected) < 30:
        raise RuntimeError(f"Insufficient eligible USD-M pairs after August-only liquidity selection: {len(selected)}")
    print(f"Frozen pre-test universe: {len(selected)} symbols; selected only from August 2026 15m volume.", flush=True)

    minute_data = {}
    failures_1m = []
    verified_1m_archives = 0
    with cf.ThreadPoolExecutor(max_workers=16) as executor:
        futures = {
            executor.submit(fetch_1m_month, symbol, month): (symbol, month)
            for symbol in selected for month in TEST_MONTHS
        }
        downloaded = {}
        for future in cf.as_completed(futures):
            symbol, month = futures[future]
            try:
                data, verified = future.result()
                downloaded.setdefault(symbol, {})[month] = data
                verified_1m_archives += int(verified)
                if not len(data):
                    failures_1m.append((symbol, month, "missing monthly 1m archive"))
            except Exception as error:
                failures_1m.append((symbol, month, str(error)[:160]))
    market15 = {}
    minute_data = {}
    incomplete_symbols = []
    coverage_by_symbol = {}
    for symbol in selected:
        chunks = [warmup[symbol][0]]
        month_parts = downloaded.get(symbol, {})
        complete = True
        minute_chunks = []
        for month in TEST_MONTHS:
            piece = month_parts.get(month)
            if piece is None or not len(piece):
                complete = False
                continue
            minute_chunks.append(piece)
        if not complete:
            incomplete_symbols.append(symbol)
            continue
        rows1 = dedupe_rows(np.vstack(minute_chunks))
        rows15 = aggregate_1m_to_15m(rows1)
        if not len(rows1) or not len(rows15):
            incomplete_symbols.append(symbol)
            continue
        combined15 = dedupe_rows(np.vstack([chunks[0], rows15]))
        # Require at least 99% 1m coverage in each month independently.
        # A high 91-day aggregate must not hide one badly incomplete month.
        symbol_month_coverage = {}
        coverage_ok = True
        import datetime
        for month in TEST_MONTHS:
            year, month_number = (int(x) for x in month.split("-"))
            month_start = datetime.datetime(year, month_number, 1, tzinfo=datetime.timezone.utc)
            if month_number == 12:
                next_start = datetime.datetime(year + 1, 1, 1, tzinfo=datetime.timezone.utc)
            else:
                next_start = datetime.datetime(year, month_number + 1, 1, tzinfo=datetime.timezone.utc)
            start_ms = int(month_start.timestamp() * 1000)
            end_ms = int(next_start.timestamp() * 1000)
            expected = int((end_ms - start_ms) / BAR_1M)
            month_rows = rows1[(rows1[:, 0] >= start_ms) & (rows1[:, 0] < end_ms)]
            coverage_pct = (100.0 * len(month_rows) / expected) if expected else 0.0
            symbol_month_coverage[month] = round(coverage_pct, 4)
            if coverage_pct < MIN_MONTHLY_1M_COVERAGE_PCT:
                coverage_ok = False
        if not coverage_ok:
            incomplete_symbols.append(symbol)
            continue
        coverage_by_symbol[symbol] = symbol_month_coverage
        minute_data[symbol] = rows1
        market15[symbol] = combined15
    if "BTCUSDT" not in market15:
        raise RuntimeError("BTCUSDT is missing complete 1m data; refusing to infer BTC regime.")
    print(f"Pairs with complete Sep-Nov 1m history: {len(market15)} / {len(selected)}.", flush=True)
    if len(market15) < 30:
        raise RuntimeError("Fewer than 30 pairs have complete Sep-Nov 1m data; replay is not meaningful.")

    times15 = {symbol: rows[:, 0].astype(np.int64) for symbol, rows in market15.items()}
    quote_prefix = {symbol: np.concatenate(([0.0], np.cumsum(rows[:, 6]))) for symbol, rows in market15.items()}
    btc = market15["BTCUSDT"]
    btc_times = times15["BTCUSDT"]
    all_times = btc_times[(btc_times >= START) & (btc_times < END)]
    signals = []
    for time_index, timestamp in enumerate(all_times):
        ranked = []
        for symbol, rows in market15.items():
            symbol_times = times15[symbol]
            index = int(np.searchsorted(symbol_times, timestamp))
            if index >= len(rows) or int(symbol_times[index]) != int(timestamp) or index < 1120:
                continue
            if index < 96 or int(symbol_times[index] - symbol_times[index - 96]) != 96 * BAR_15M:
                continue
            quote_volume = float(quote_prefix[symbol][index + 1] - quote_prefix[symbol][index - 95])
            if quote_volume < MIN_24H_QV:
                continue
            previous = float(rows[index - 96, 4])
            last = float(rows[index, 4])
            if previous <= 0:
                continue
            change = (last / previous - 1.0) * 100.0
            rank = abs(change) * 0.70 + math.log1p(quote_volume) * 0.30
            ranked.append((rank, symbol, index, change))
        ranked.sort(reverse=True)
        deep = ranked[:TOP_SCAN]

        btc_index = int(np.searchsorted(btc_times, timestamp))
        btc_trend = "UNKNOWN"
        if btc_index < len(btc) and int(btc_times[btc_index]) == int(timestamp):
            hourly_indices = BASE.close_indices(btc_index, int(timestamp), 3_600_000, 4, 80)
            if hourly_indices and hourly_indices[0] >= 0:
                closes = btc[hourly_indices, 4].tolist()
                fast = BASE.ema(closes, 9)
                slow = BASE.ema(closes, 21)
                if fast > slow * 1.001:
                    btc_trend = "BULL"
                elif fast < slow * 0.999:
                    btc_trend = "BEAR"
                else:
                    btc_trend = "SIDEWAYS"
        viable = []
        for _, symbol, index, change in deep:
            candidate = BASE.signal(market15[symbol], index, symbol, change, btc_trend)
            if candidate is not None:
                viable.append(candidate)
        viable.sort(key=lambda row: row["score"], reverse=True)
        for candidate in viable[:TOP_DISPLAY]:
            signals.append(candidate)
        if time_index and time_index % 500 == 0:
            print(f"15m scan snapshots {time_index}/{len(all_times)}; candidates={len(signals)}", flush=True)

    if not signals:
        raise RuntimeError("No V2.9 15m candidates were generated; no accuracy numbers will be manufactured.")
    print(f"Generated {len(signals)} top-{TOP_DISPLAY} 15m candidates from the frozen universe.", flush=True)

    baseline_raw = []
    hybrid_confirmed_raw = []
    hybrid_high_confidence_raw = []
    setup_counts = {"FALSE_BREAK_RECLAIM": 0, "CONTINUATION_BREAK": 0}
    candidate_counts = {
        "15m_candidates": len(signals), "baseline_executable": 0,
        "hybrid_confirmed": 0, "hybrid_high_confidence": 0,
        "hybrid_below_confidence_threshold": 0,
    }
    for candidate in signals:
        symbol = candidate["symbol"]
        rows15 = market15[symbol]
        index15 = int(np.searchsorted(times15[symbol], int(candidate["time"])))
        rows1 = minute_data[symbol]
        baseline_trade = build_trade(candidate, rows15, index15, rows1, baseline=True)
        if baseline_trade is not None:
            baseline_raw.append(baseline_trade)
            candidate_counts["baseline_executable"] += 1
        hybrid_trade = build_trade(candidate, rows15, index15, rows1, baseline=False)
        if hybrid_trade is not None:
            hybrid_confirmed_raw.append(hybrid_trade)
            candidate_counts["hybrid_confirmed"] += 1
            setup_counts[hybrid_trade["setup"]] = setup_counts.get(hybrid_trade["setup"], 0) + 1
            if float(hybrid_trade["entry_confidence"]) >= MIN_ENTRY_CONFIDENCE:
                hybrid_high_confidence_raw.append(hybrid_trade)
                candidate_counts["hybrid_high_confidence"] += 1
            else:
                candidate_counts["hybrid_below_confidence_threshold"] += 1

    baseline = cooldown_filter(baseline_raw)
    hybrid_all_confirmed = cooldown_filter(hybrid_confirmed_raw)
    hybrid = cooldown_filter(hybrid_high_confidence_raw)
    all_trade_sets = {
        "baseline_15m_signal_next_1m_open": baseline,
        "hybrid_all_confirmed": hybrid_all_confirmed,
        "hybrid_high_confidence": hybrid,
        "hybrid_false_break_reclaim": cooldown_filter([row for row in hybrid_high_confidence_raw if row["setup"] == "FALSE_BREAK_RECLAIM"]),
        "hybrid_continuation_break": cooldown_filter([row for row in hybrid_high_confidence_raw if row["setup"] == "CONTINUATION_BREAK"]),
    }

    period_results = {}
    for month in TEST_MONTHS:
        period_results[month] = {}
        for name, trades in all_trade_sets.items():
            period_trades = [row for row in trades if month_name(row["entry_time"]) == month]
            period_results[month][name] = summarize(period_trades)
    combined = {name: summarize(trades) for name, trades in all_trade_sets.items()}
    report = {
        "strategy": "Original V2.9 deterministic 15m + 1h + 4h trend scanner; 1m closed-candle entry confirmation and 1m outcome replay",
        "market": "Binance USD-M Futures USDT perpetual contracts",
        "period_utc": "2026-09-01 00:00 to 2026-11-30 23:59 UTC (91 calendar days)",
        "universe": {
            "selected_symbols": len(selected), "complete_symbols": len(market15),
            "minimum_monthly_1m_coverage_pct": MIN_MONTHLY_1M_COVERAGE_PCT,
            "selection_rule": "Top 250 eligible symbols ranked by 24h USDT quote volume at 2026-08-31 close; only pre-test data used",
            "scan_limit": TOP_SCAN, "display_limit_per_15m_snapshot": TOP_DISPLAY,
            "minimum_rolling_24h_quote_volume_usdt": MIN_24H_QV,
        },
        "fixed_user_constraints": {
            "minimum_15m_ATR_pct": MIN_ATR_PCT, "maximum_15m_ATR_pct": MAX_ATR_PCT,
            "minimum_15m_relative_volume": MIN_REL_VOLUME, "stop_target_policy": "No fixed percentage cap/floor; structural stop beyond the confirmed 1m invalidation wick/local structure; target re-based at actual entry and capped ahead of the nearest confirmed 1m/15m/1h/4h opposing pivot, with cost-positive target validation.",
            "minimum_entry_confidence_score": MIN_ENTRY_CONFIDENCE,
            "confidence_score_is_probability": False,
            "maximum_confirmation_wait_minutes": MAX_CONFIRM_MINUTES,
            "maximum_holding_minutes": MAX_HOLD_MINUTES,
            "fee_per_side_pct": FEE_PER_SIDE_PCT, "slippage_per_side_pct": SLIPPAGE_PER_SIDE_PCT,
        },
        "entry_logic": {
            "baseline": "V2.9 15m candidate; enter at next 1m candle open",
            "hybrid": "Keep V2.9 15m/1h/4h trend and indicator vote framework; wait up to 10 closed 1m candles for a separate-candle sweep/reclaim or 5-bar range break; enter at next 1m open only if actual-fill drift, multi-timeframe trend, 1m momentum, candle quality and score support the direction.",
            "confidence": "Deterministic 0-100 conviction score from 15m/1h/4h alignment, 1m momentum, confirmation candle close location, 1m relative volume, original V2.9 signal score, BTC regime, setup type, target runway and structural reward/risk. Score is not a guaranteed probability.",
            "false_break": "A sweep candle and reclaim candle must be separate 1m bars; same-bar sweep/reclaim is not accepted",
            "continuation": "A 1m close must break the preceding 5 completed 1m candle range",
            "entry_fill": "Next 1m candle open for both baseline and hybrid; hybrid confirmation is known only after its candle closes.",
            "stop": "Baseline preserves the V2.9 dynamic multi-timeframe stop. Hybrid places stop beyond the false-break wick or local 5-bar structure by 0.12 of 1m ATR; no fixed percentage cap.",
            "target": "Rebase the original V2.9 dynamic target to the actual next-1m-open entry; cap it before the nearest confirmed opposing 1m/15m/1h/4h pivot. Reject when the barrier blocks the target or modeled target execution cannot clear fees and slippage.",
            "exit": "First target/stop event within 60 minutes; if both hit in one 1m candle, conservatively count stop-first; otherwise time-exit",
            "cooldown": "60-minute per-symbol cooldown applied independently to each cohort",
        },
        "results": {
            "candidate_counts": candidate_counts,
            "rejection_diagnostics": dict(sorted(REJECTION_COUNTS.items())),
            "setup_counts_before_cooldown": setup_counts,
            "baseline": combined["baseline_15m_signal_next_1m_open"],
            "hybrid": combined["hybrid_high_confidence"],
            "hybrid_all_confirmed": combined["hybrid_all_confirmed"],
            "hybrid_high_confidence": combined["hybrid_high_confidence"],
            "confidence_bands": {
                f"{lower}-{upper - 1}": summarize([row for row in hybrid_all_confirmed if lower <= float(row["entry_confidence"]) < upper])
                for lower, upper in ((60, 75), (75, 80), (80, 85), (85, 90), (90, 101))
            },
            "false_break_only": combined["hybrid_false_break_reclaim"],
            "continuation_only": combined["hybrid_continuation_break"],
            "by_month": period_results,
        },
        "data_integrity": {
            "august_15m_universe_archives_with_checksum": sum(int(warmup[s][2]) for s in warmup),
            "verified_1m_month_archives": verified_1m_archives,
            "warmup_fetch_errors": len(failures_warm),
            "1m_missing_or_failed_archives": len(failures_1m),
            "symbols_skipped_incomplete_1m": len(incomplete_symbols),
            "minimum_coverage_pct_by_month": {
                month: round(min((values[month] for values in coverage_by_symbol.values()), default=0.0), 4)
                for month in TEST_MONTHS
            },
            "median_coverage_pct_by_month": {
                month: round(float(np.median([values[month] for values in coverage_by_symbol.values()])), 4)
                if coverage_by_symbol else None
                for month in TEST_MONTHS
            },
        },
        "sample_size_gate": {
            "minimum_post_cooldown_high_confidence_trades_for_interpretable_result": 400,
            "actual_post_cooldown_high_confidence_trades": len(hybrid),
            "gate_passed": len(hybrid) >= 400,
        },
        "limitations": [
            "1m OHLC resolves ordering across different minutes, but cannot prove the order of high/low events within the same 1m candle; same-minute target/stop is stop-first.",
            "Historical 1-second ticker/trade path is not reconstructed from 1m candles. The live app must use WebSocket ticks for live exits; this replay validates 1m entry confirmation and 1m stop/target path only.",
            "Funding, liquidation, market impact and portfolio-level five-slot concurrency are excluded; fee and slippage assumptions are explicit model inputs.",
            "The universe uses current Data Vision symbol folders and August 2026 liquidity ranking; delisted contracts unavailable in the archive listing may be excluded.",
            "The 15m strategy is the V2.9 deterministic scanner; high-confidence entry/target intelligence is a research variant and is not yet promoted into the APK.",
            "The 0-100 confidence score is a deterministic confluence score, not a statistically calibrated target-hit probability or guarantee; confidence bands must be checked on untouched windows.",
            "A high gross +0.30% excursion rate is not equivalent to a net winning trade.",
            "Trades are skipped if any minute is missing between signal and confirmation or in the 60-minute replay window.",
            "Stop gaps are filled at the adverse 1m open; target gaps use the target limit conservatively. Intraminute sequence remains unknown.",
            "Removing the stop-distance cap can lower stop-hit frequency while increasing the loss size when a stop is hit; compare stop distance and net expectancy, not SL-first alone.",
        ],
    }
    (OUT / "v29-1m-hybrid-replay-summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    csv_rows = []
    for cohort, trades in all_trade_sets.items():
        for trade in trades:
            csv_rows.append({"cohort": cohort, **trade})
    # Always emit the CSV, including a header-only file for a valid zero-trade
    # outcome, so the workflow's artifact/publish step never fails on a missing path.
    csv_fields = list(csv_rows[0]) if csv_rows else [
        "cohort", "time", "entry_time", "symbol", "side", "setup", "score", "votes",
        "atr_15m_pct", "relative_volume_15m", "rsi_15m", "btc_regime",
        "entry_reference", "entry_fill", "dynamic_target", "dynamic_stop",
        "target_distance_pct", "stop_distance_pct", "outcome", "exit_reference",
        "exit_fill", "target_first", "stop_first", "same_1m_bar_ambiguous",
        "touch_0.30_1m", "touch_0.30_5m", "touch_0.30_15m", "touch_0.30_30m",
        "entry_confidence", "trend_alignment_count", "momentum_1m_atr", "candle_quality",
        "volume_ratio_1m", "btc_alignment", "target_source", "target_obstacle_price", "entry_gap_atr",
        "touch_0.30_60m", "touch_0.30_before_exit", "mae_60m_pct", "mfe_60m_pct",
        "gross_pct", "fee_round_trip_pct", "net_pct", "exit_minutes"
    ]
    with (OUT / "v29-1m-hybrid-replay-trades.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=csv_fields)
        writer.writeheader()
        writer.writerows(csv_rows)

    lines = [
        "# SPLED V2.9 — 1m confirmation precision replay", "",
        f"- Period: {report['period_utc']}",
        f"- Universe: {len(market15)} complete symbols; selected {len(selected)} before test window",
        "- Original 15m + 1h + 4h deterministic scanner preserved; test changes only execution confirmation and replay granularity.",
        f"- Costs: {FEE_PER_SIDE_PCT:.3f}% fee per side + {SLIPPAGE_PER_SIDE_PCT:.3f}% slippage per side.",
        "- Stop/target are structure-based; invalid setups are rejected, never forced into the configured bounds.", "",
        "## Overall comparison", "",
        "| Cohort | Trades | Target first | SL first | Same-1m ambiguous | +0.3% 15m | +0.3% 30m | +0.3% 60m | +0.3% before exit | Net-positive | Mean net/trade | PF |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name in ("baseline_15m_signal_next_1m_open", "hybrid_all_confirmed", "hybrid_high_confidence", "hybrid_false_break_reclaim", "hybrid_continuation_break"):
        m = combined[name]
        lines.append(
            f"| {name} | {m.get('trades',0)} | {m.get('target_first_pct','—')}% | {m.get('stop_first_pct','—')}% | "
            f"{m.get('same_1m_bar_ambiguous_pct','—')}% | {m.get('touch_0.30_15m_gross_pct','—')}% | "
            f"{m.get('touch_0.30_30m_gross_pct','—')}% | {m.get('touch_0.30_60m_gross_pct','—')}% | "
            f"{m.get('touch_0.30_before_exit_pct','—')}% | {m.get('net_positive_pct','—')}% | "
            f"{m.get('mean_net_per_trade_pct','—')}% | {m.get('profit_factor','—')} |"
        )
    lines += ["", "## Monthly holdout slices", "",
              "| Month | Cohort | Trades | Target first | SL first | +0.3% 15m | +0.3% 30m | +0.3% 60m | Mean net/trade | PF |",
              "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for month, groups in period_results.items():
        for name in ("baseline_15m_signal_next_1m_open", "hybrid_all_confirmed", "hybrid_high_confidence"):
            m = groups[name]
            lines.append(
                f"| {month} | {name} | {m.get('trades',0)} | {m.get('target_first_pct','—')}% | "
                f"{m.get('stop_first_pct','—')}% | {m.get('touch_0.30_15m_gross_pct','—')}% | "
                f"{m.get('touch_0.30_30m_gross_pct','—')}% | {m.get('touch_0.30_60m_gross_pct','—')}% | "
                f"{m.get('mean_net_per_trade_pct','—')}% | {m.get('profit_factor','—')} |"
            )
    lines += [
        "", "## Decision gate", "",
        f"- 400-trade minimum: {'PASS' if len(hybrid) >= 400 else 'NOT MET'} ({len(hybrid)} post-cooldown high-confidence trades at score >= {MIN_ENTRY_CONFIDENCE:.0f}).",
        "- This is a research-only result. Do not promote the new entry/target layer unless independent month slices are positive, the confidence bands improve monotonically, and the 400-trade gate is met.",
        "", "## Interpretation and limitations", "",
    ]
    lines.extend(f"- {limitation}" for limitation in report["limitations"])
    (OUT / "v29-1m-hybrid-replay-summary.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines), flush=True)

if __name__ == "__main__":
    main()
