#!/usr/bin/env python3
"""Causal adaptive market-structure exit research for isolated SPLED V2.9 signals.

All adaptive candidates use a market-derived invalidation level and no fixed
percentage stop or take-profit. Initial invalidation comes from recent 1m swing
structure plus a local ATR buffer. Trail/momentum variants exit when structure
or trend weakens. The pre-existing 60-minute horizon is only a time cap.
"""
import concurrent.futures as cf
import csv
import datetime as dt
import hashlib
import json
import math
import urllib.error
from pathlib import Path

import numpy as np
import v29_atr1_entry_confirmation as base
import v29_entry_1m_compare as base1m

ROOT = Path(".")
SIGNAL_CSV = ROOT / "results" / "v29-entry-raw-signal-candidates.csv"
OUT = ROOT / "results"
BAR_MS = 60_000
HORIZON = 60
SLIP = float(base.ENTRY_SLIPPAGE)
FEE = float(base.ENTRY_FEE)
ARCHIVE = base.ARCHIVE


def fetch_day(symbol, day):
    name = f"{symbol}-1m-{day}.zip"
    url = f"{ARCHIVE}/data/futures/um/daily/klines/{symbol}/1m/{name}"
    try:
        blob = base.get(url, timeout=35)
        checksum = base.get(url + ".CHECKSUM", timeout=20).decode("utf-8", "replace").strip().split()
        if not checksum or hashlib.sha256(blob).hexdigest().lower() != checksum[0].lower():
            raise RuntimeError("checksum mismatch or missing")
        return base.parse_zip(blob), True, None
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return np.empty((0, 7), dtype=np.float64), False, "NOT_FOUND"
        return np.empty((0, 7), dtype=np.float64), False, f"HTTP_{exc.code}"
    except Exception as exc:
        return np.empty((0, 7), dtype=np.float64), False, str(exc)[:120]


def ema_series(rows, period):
    values = np.asarray(rows[:, 4], dtype=np.float64)
    times = rows[:, 0].astype(np.int64)
    out = np.full(len(values), np.nan, dtype=np.float64)
    start = 0
    k = 2.0 / (period + 1.0)
    for i in range(len(values)):
        if i > 0 and times[i] != times[i - 1] + BAR_MS:
            start = i
        if i - start == period - 1:
            out[i] = float(np.mean(values[start:i + 1]))
        elif i - start >= period:
            out[i] = values[i] * k + out[i - 1] * (1.0 - k)
    return out


def atr_series(rows, period=14):
    n = len(rows)
    high, low, close = rows[:, 2], rows[:, 3], rows[:, 4]
    times = rows[:, 0].astype(np.int64)
    tr = np.zeros(n, dtype=np.float64)
    run_start = 0
    for i in range(n):
        if i == 0 or times[i] != times[i - 1] + BAR_MS:
            run_start = i
            tr[i] = high[i] - low[i]
        else:
            tr[i] = max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
    cs = np.cumsum(tr)
    out = np.full(n, np.nan, dtype=np.float64)
    for i in range(n):
        if i - run_start + 1 >= period:
            out[i] = (cs[i] - (cs[i - period] if i >= period else 0.0)) / period
    return out


def profit_metrics(fill, exit_reference, side):
    is_long = side == "LONG"
    exit_fill = exit_reference * (1.0 - SLIP if is_long else 1.0 + SLIP)
    gross = ((exit_fill / fill - 1.0) * 100.0 if is_long
             else (fill / exit_fill - 1.0) * 100.0)
    fees = FEE * 100.0 + (exit_fill / fill) * FEE * 100.0
    return round(gross - fees, 6), exit_fill


def choose_one_minute_confirmation(signal, rows, idx0):
    """Causal 1m retest/reclaim or continuation; fill at the following 1m open."""
    side = signal["side"]
    is_long = side == "LONG"
    signal_close = float(signal["entry"])
    level = float(signal["swing_level"])
    atr_abs = float(signal["atr_abs"])
    for wait in range(5):
        j = idx0 + wait
        if j >= len(rows) or int(rows[j, 0]) != int(rows[idx0, 0]) + wait * BAR_MS:
            break
        candle = rows[j]
        op, high, low, close = map(float, (candle[1], candle[2], candle[3], candle[4]))
        span = high - low
        if span <= 0 or close <= 0:
            continue
        body = abs(close - op) / span
        close_location = (close - low) / span
        drift = (close / signal_close - 1.0) * 100.0
        if abs(drift) > 0.40:
            continue
        if is_long:
            invalidated = close < level - 0.45 * atr_abs
            retest = (low <= level + 0.40 * atr_abs and low >= level - 0.45 * atr_abs
                      and close > level and close > op and close_location >= 0.55)
            continuation = close > signal_close and close > op and body >= 0.30 and close_location >= 0.62
        else:
            invalidated = close > level + 0.45 * atr_abs
            retest = (high >= level - 0.40 * atr_abs and high <= level + 0.45 * atr_abs
                      and close < level and close < op and close_location <= 0.45)
            continuation = close < signal_close and close < op and body >= 0.30 and close_location <= 0.38
        if invalidated:
            continue
        if retest or continuation:
            entry_idx = j + 1
            if entry_idx >= len(rows) or int(rows[entry_idx, 0]) != int(candle[0]) + BAR_MS:
                continue
            return {
                "index": entry_idx,
                "entry_time": int(rows[entry_idx, 0]),
                "confirmation_wait_minutes": wait + 1,
                "confirmation_type": "RETEST_RECLAIM" if retest else "MOMENTUM_CONTINUATION",
                "entry_drift_pct": drift,
            }, None
    return None, "NO_1M_PRICE_CONFIRMATION"


def simulate_adaptive(rows, idx, side, fill, atr, ema9, ema21, spec):
    lookback = spec["lookback"]
    if idx < max(lookback, 30) or idx + HORIZON > len(rows):
        return None, "INSUFFICIENT_HISTORY_OR_FUTURE"
    prior_context = rows[idx - 30:idx]
    pre_expected = int(prior_context[0, 0]) + np.arange(30, dtype=np.int64) * BAR_MS
    if not np.array_equal(prior_context[:, 0].astype(np.int64), pre_expected):
        return None, "GAPPED_PRE_ENTRY_CONTEXT"
    bars = rows[idx:idx + HORIZON]
    expected = int(bars[0, 0]) + np.arange(HORIZON, dtype=np.int64) * BAR_MS
    if not np.array_equal(bars[:, 0].astype(np.int64), expected):
        return None, "GAPPED_1M_WINDOW"
    atr0 = float(atr[idx - 1])
    if not math.isfinite(atr0) or atr0 <= 0:
        return None, "NO_PRE_ENTRY_ATR"

    is_long = side == "LONG"
    prior = rows[idx - lookback:idx]
    buffer_abs = float(spec["buffer_atr"]) * atr0
    stop = (float(np.min(prior[:, 3])) - buffer_abs if is_long
            else float(np.max(prior[:, 2])) + buffer_abs)
    stop_reason = "STRUCTURE_INVALIDATION"
    if (is_long and stop >= fill) or ((not is_long) and stop <= fill) or stop <= 0:
        return None, "STRUCTURE_ALREADY_INVALID"
    initial_risk_pct = abs(fill - stop) / fill * 100.0
    initial_stop = stop
    best_high = fill
    best_low = fill
    exit_reference = float(bars[-1, 4])
    exit_reason = "TIME_CAP_60M"
    exit_bar = HORIZON - 1
    exit_minute = HORIZON
    stopped = False

    for i, bar in enumerate(bars):
        absolute_i = idx + i
        # Ratchet a chandelier using only information available before this bar.
        if spec.get("chandelier") is not None and i > 0:
            atr_prev = float(atr[absolute_i - 1])
            if math.isfinite(atr_prev) and atr_prev > 0:
                k = float(spec["chandelier"])
                candidate = (best_high - k * atr_prev if is_long else best_low + k * atr_prev)
                if is_long and candidate > stop:
                    stop = candidate
                    stop_reason = "CHANDELIER_TRAIL"
                elif (not is_long) and candidate < stop:
                    stop = candidate
                    stop_reason = "CHANDELIER_TRAIL"

        # Confirm a 2-left / 2-right 1m swing before using it as a ratcheting stop.
        if spec.get("pivot_trail") and i >= 5:
            center = absolute_i - 3
            window = rows[center - 2:center + 3]
            if len(window) == 5:
                atr_pivot = float(atr[center])
                if math.isfinite(atr_pivot) and atr_pivot > 0:
                    pad = float(spec["buffer_atr"]) * atr_pivot
                    if is_long:
                        pivot = float(rows[center, 3])
                        if pivot <= float(np.min(window[:, 3])) + 1e-12 and pivot - pad > stop:
                            stop = pivot - pad
                            stop_reason = "CONFIRMED_SWING_TRAIL"
                    else:
                        pivot = float(rows[center, 2])
                        if pivot >= float(np.max(window[:, 2])) - 1e-12 and pivot + pad < stop:
                            stop = pivot + pad
                            stop_reason = "CONFIRMED_SWING_TRAIL"

        op, high, low, close = map(float, (bar[1], bar[2], bar[3], bar[4]))
        stop_hit = (op <= stop or low <= stop) if is_long else (op >= stop or high >= stop)
        if stop_hit:
            # Gaps through the stop are filled at the open, never at the stale stop.
            exit_reference = op if ((is_long and op <= stop) or ((not is_long) and op >= stop)) else stop
            exit_reason = stop_reason
            exit_bar = i
            exit_minute = i + 1
            stopped = True
            break

        # Momentum exit is known only after the minute closes; execute at next minute open.
        if spec.get("ema_exit"):
            f_prev, s_prev = float(ema9[absolute_i - 1]), float(ema21[absolute_i - 1])
            f_now, s_now = float(ema9[absolute_i]), float(ema21[absolute_i])
            cross_against = (f_prev >= s_prev and f_now < s_now) if is_long else (f_prev <= s_prev and f_now > s_now)
            if all(math.isfinite(x) for x in (f_prev, s_prev, f_now, s_now)) and cross_against:
                if i + 1 < HORIZON:
                    exit_reference = float(rows[absolute_i + 1, 1])
                else:
                    exit_reference = close
                exit_reason = "EMA9_21_MOMENTUM_REVERSAL"
                exit_bar = i
                exit_minute = i + 1
                break

        best_high = max(best_high, high)
        best_low = min(best_low, low)

    active = bars[:exit_bar + 1]
    mae = (max(0.0, (fill - float(np.min(active[:, 3]))) / fill * 100.0) if is_long
           else max(0.0, (float(np.max(active[:, 2])) - fill) / fill * 100.0))
    mfe = (max(0.0, (float(np.max(active[:, 2])) - fill) / fill * 100.0) if is_long
           else max(0.0, (fill - float(np.min(active[:, 3]))) / fill * 100.0))
    # +0.30% is recorded as a diagnostic only; it never controls an exit.
    before_exit = bars if exit_reason == "TIME_CAP_60M" else bars[:exit_bar]
    touch03_before_exit = any(
        (float(b[2]) >= fill * 1.003 if is_long else float(b[3]) <= fill * 0.997)
        for b in before_exit
    )
    net, exit_fill = profit_metrics(fill, exit_reference, side)
    same_bar_ambiguous = stopped and (
        float(bars[exit_bar, 2]) >= fill * 1.003 if is_long else float(bars[exit_bar, 3]) <= fill * 0.997
    )
    return {
        "outcome": exit_reason,
        "net_pct": net,
        "exit_fill": exit_fill,
        "exit_minute": exit_minute,
        "initial_structure_stop": round(initial_stop, 10),
        "initial_structure_risk_pct": round(initial_risk_pct, 5),
        "touch_0.30_before_exit_diagnostic": int(touch03_before_exit),
        "mae_active_pct": round(mae, 5),
        "mfe_active_pct": round(mfe, 5),
        "same_bar_stop_ambiguity": int(same_bar_ambiguous),
    }, None


def summary(rows):
    if not rows:
        return {"trades": 0}
    nets = np.asarray([float(r["net_pct"]) for r in rows], dtype=np.float64)
    wins = nets[nets > 0]
    losses = nets[nets < 0]
    reasons = {}
    for r in rows:
        reasons[r["outcome"]] = reasons.get(r["outcome"], 0) + 1
    risks = np.asarray([float(r["initial_structure_risk_pct"]) for r in rows if "initial_structure_risk_pct" in r], dtype=np.float64)
    mae_values = [float(r["mae_active_pct"]) for r in rows if "mae_active_pct" in r]
    mfe_values = [float(r["mfe_active_pct"]) for r in rows if "mfe_active_pct" in r]
    touch_values = [int(r["touch_0.30_before_exit_diagnostic"]) for r in rows if "touch_0.30_before_exit_diagnostic" in r]
    holding_values = [float(r["exit_minute"]) for r in rows if "exit_minute" in r]
    return {
        "trades": len(rows),
        "net_positive_pct": round(float(np.mean(nets > 0)) * 100, 2),
        "mean_net_pct": round(float(np.mean(nets)), 4),
        "median_net_pct": round(float(np.median(nets)), 4),
        "profit_factor": round(float(np.sum(wins) / abs(np.sum(losses))), 3) if len(losses) else None,
        "diagnostic_gross_0.30_touch_before_exit_pct": round(100 * sum(touch_values) / len(touch_values), 2) if touch_values else None,
        "median_initial_structure_risk_pct": round(float(np.median(risks)), 4) if len(risks) else None,
        "p90_initial_structure_risk_pct": round(float(np.percentile(risks, 90)), 4) if len(risks) else None,
        "median_MAE_pct": round(float(np.median(mae_values)), 4) if mae_values else None,
        "median_MFE_pct": round(float(np.median(mfe_values)), 4) if mfe_values else None,
        "median_holding_minutes": round(float(np.median(holding_values)), 2) if holding_values else None,
        "same_bar_stop_and_0.30_touch_pct": round(100 * sum(int(r.get("same_bar_stop_ambiguity", 0)) for r in rows) / len(rows), 2),
        "exit_reason_counts": reasons,
    }


def month_of(ts):
    return dt.datetime.fromtimestamp(int(ts) / 1000, dt.timezone.utc).strftime("%Y-%m")


def main():
    with SIGNAL_CSV.open(newline="", encoding="utf-8") as f:
        cohort = list(csv.DictReader(f))
    if len(cohort) < 400:
        raise RuntimeError(f"Expected >=400 causal scanner candidates, found {len(cohort)}")

    requested = set()
    for r in cohort:
        first = int(r["time"]) + 900_000
        start = first - 60 * BAR_MS
        end = first + (HORIZON + 6) * BAR_MS
        day = dt.datetime.fromtimestamp(start / 1000, dt.timezone.utc).date()
        last = dt.datetime.fromtimestamp(end / 1000, dt.timezone.utc).date()
        while day <= last:
            requested.add((r["symbol"], day.isoformat()))
            day += dt.timedelta(days=1)
    print(f"Adaptive exit study: {len(cohort)} causal V2.9 signals; {len(requested)} 1m daily archives.", flush=True)

    daily, missing, checksum_ok = {}, {}, 0
    with cf.ThreadPoolExecutor(max_workers=32) as pool:
        futs = {pool.submit(fetch_day, s, d): (s, d) for s, d in sorted(requested)}
        for count, fut in enumerate(cf.as_completed(futs), 1):
            key = futs[fut]
            arr, ok, err = fut.result()
            if len(arr):
                daily[key] = arr
                checksum_ok += int(ok)
            elif err:
                missing[key] = err
            if count % 500 == 0:
                print(f"Fetched {count}/{len(requested)}; checksum_verified={checksum_ok}; missing={len(missing)}", flush=True)

    grouped = {}
    for (sym, _), arr in daily.items():
        grouped.setdefault(sym, []).append(arr)
    markets, indicators = {}, {}
    for sym, chunks in grouped.items():
        arr = np.vstack(chunks)
        arr = arr[np.argsort(arr[:, 0])]
        arr = arr[np.concatenate(([True], np.diff(arr[:, 0]) > 0))]
        markets[sym] = arr
        indicators[sym] = {
            "atr": atr_series(arr, 14),
            "ema9": ema_series(arr, 9),
            "ema21": ema_series(arr, 21),
        }

    # Every initial invalidation is market-derived; no fixed percentage SL/TP.
    specs = [
        {"name": "STRUCTURE_10_STATIC", "lookback": 10, "buffer_atr": 0.25},
        {"name": "STRUCTURE_20_STATIC", "lookback": 20, "buffer_atr": 0.25},
        {"name": "STRUCTURE_30_STATIC", "lookback": 30, "buffer_atr": 0.25},
        {"name": "STRUCTURE_20_BUFFER_0.10_ATR", "lookback": 20, "buffer_atr": 0.10},
        {"name": "STRUCTURE_20_BUFFER_0.40_ATR", "lookback": 20, "buffer_atr": 0.40},
        {"name": "CHAND_20_ATR_2.0", "lookback": 20, "buffer_atr": 0.25, "chandelier": 2.0},
        {"name": "CHAND_20_ATR_2.5", "lookback": 20, "buffer_atr": 0.25, "chandelier": 2.5},
        {"name": "CHAND_20_ATR_3.0", "lookback": 20, "buffer_atr": 0.25, "chandelier": 3.0},
        {"name": "PIVOT_TRAIL_20", "lookback": 20, "buffer_atr": 0.25, "pivot_trail": True},
        {"name": "EMA_REVERSAL_20", "lookback": 20, "buffer_atr": 0.25, "ema_exit": True},
        {"name": "PIVOT_PLUS_EMA_20", "lookback": 20, "buffer_atr": 0.25, "pivot_trail": True, "ema_exit": True},
    ]
    entry_methods = ("NEXT_1M_OPEN", "ONE_MINUTE_CONFIRM")
    results = {(method, spec["name"]): [] for method in entry_methods for spec in specs}
    controls = {method: [] for method in entry_methods}
    entry_rejects = {method: {} for method in entry_methods}
    strategy_rejects = {method: {spec["name"]: {} for spec in specs} for method in entry_methods}
    cooldowns = {method: {} for method in entry_methods}
    candidate_seen = {method: 0 for method in entry_methods}
    entry_seen = {method: 0 for method in entry_methods}

    def reject_entry(method, reason):
        bucket = entry_rejects[method]
        bucket[reason] = bucket.get(reason, 0) + 1

    def reject_strategy(method, strategy, reason):
        bucket = strategy_rejects[method][strategy]
        bucket[reason] = bucket.get(reason, 0) + 1

    for signal in cohort:
        sym = signal["symbol"]
        if sym not in markets:
            for method in entry_methods:
                reject_entry(method, "NO_1M_DATA")
            continue
        rows = markets[sym]
        ts = rows[:, 0].astype(np.int64)
        signal_time = int(signal["time"])
        first = signal_time + 900_000
        idx0 = int(np.searchsorted(ts, first))
        if idx0 >= len(ts) or int(ts[idx0]) != first:
            for method in entry_methods:
                reject_entry(method, "MISSING_FIRST_1M_OPEN")
            continue

        entry_choices = {
            "NEXT_1M_OPEN": ({
                "index": idx0, "entry_time": first, "confirmation_wait_minutes": 0,
                "confirmation_type": "IMMEDIATE",
                "entry_drift_pct": (float(rows[idx0, 1]) / float(signal["entry"]) - 1.0) * 100.0,
            }, None),
            "ONE_MINUTE_CONFIRM": choose_one_minute_confirmation(signal, rows, idx0),
        }
        for method, (choice, choice_error) in entry_choices.items():
            candidate_seen[method] += 1
            if choice is None:
                reject_entry(method, choice_error or "ENTRY_NOT_AVAILABLE")
                continue
            entry_idx = int(choice["index"])
            entry_time = int(rows[entry_idx, 0])
            prev_entry = cooldowns[method].get(sym)
            if prev_entry is not None and entry_time - prev_entry < 60 * 60 * 1000:
                reject_entry(method, "60M_SYMBOL_COOLDOWN")
                continue
            if entry_idx + HORIZON > len(rows):
                reject_entry(method, "INSUFFICIENT_FUTURE_60M")
                continue

            side = signal["side"]
            is_long = side == "LONG"
            fill = float(rows[entry_idx, 1]) * (1 + SLIP if is_long else 1 - SLIP)
            ind = indicators[sym]
            method_outputs = {}
            for spec in specs:
                out, reason = simulate_adaptive(rows, entry_idx, side, fill,
                                                ind["atr"], ind["ema9"], ind["ema21"], spec)
                if out is None:
                    reject_strategy(method, spec["name"], reason or "ADAPTIVE_EXIT_UNAVAILABLE")
                    continue
                method_outputs[spec["name"]] = out

            if not method_outputs:
                reject_entry(method, "NO_VALID_MARKET_STRUCTURE_STOP")
                continue
            cooldowns[method][sym] = entry_time
            entry_seen[method] += 1
            control = base1m.simulate_exit(rows, entry_idx, side, fill, stop_pct=1.20, target_pct=0.30)
            if control is not None:
                controls[method].append({
                    "signal_time": signal_time, "symbol": sym, "side": side,
                    "net_pct": control["net_pct"], "outcome": control["outcome"],
                    "touch_0.30_before_exit_diagnostic": int(control["touch_0.30_before_sl"]),
                })
            for spec in specs:
                name = spec["name"]
                if name not in method_outputs:
                    continue
                results[(method, name)].append({
                    "signal_time": signal_time, "entry_time": entry_time,
                    "symbol": sym, "side": side, "entry_method": method,
                    "scanner_rank": int(float(signal.get("scanner_rank", 0) or 0)),
                    "entry_fill": fill, "entry_drift_pct": round(float(choice["entry_drift_pct"]), 5),
                    "confirmation_wait_minutes": int(choice["confirmation_wait_minutes"]),
                    "confirmation_type": choice["confirmation_type"],
                    "strategy": name, **method_outputs[name],
                })
        if sum(entry_seen.values()) and sum(entry_seen.values()) % 1000 == 0:
            print(f"Admitted causal entries: immediate={entry_seen['NEXT_1M_OPEN']}; confirmation={entry_seen['ONE_MINUTE_CONFIRM']}", flush=True)

    months = sorted({month_of(r["signal_time"]) for values in results.values() for r in values})
    report = {
        "methodology": "Signals are saved at their own 15m close before any post-signal 5m confirmation is examined. Immediate entry is the first 1m open after that close. Alternative entry is a completed 1m retest/reclaim or continuation within five minutes, filled at the next 1m open. Adaptive exits use only prior/closed 1m structure, volatility and momentum. No adaptive candidate has a fixed percentage stop or profit target; the existing 60m maximum research horizon is retained.",
        "raw_causal_scanner_candidates": len(cohort),
        "entry_methods": {},
        "monthly_coverage": months,
        "costs": {"fee_per_side_pct": FEE * 100, "slippage_per_side_pct": SLIP * 100},
        "data": {"requested_symbol_days": len(requested), "checksum_verified_archives": checksum_ok,
                 "missing_or_failed_archives": len(missing), "symbols": len(markets)},
        "fixed_control": {},
        "adaptive_strategies": {},
    }
    for method in entry_methods:
        report["entry_methods"][method] = {
            "candidates_seen": candidate_seen[method],
            "executed_entries_after_60m_symbol_cooldown": entry_seen[method],
            "entry_rejections": entry_rejects[method],
            "strategy_rejections": strategy_rejects[method],
            "fixed_tp0.30_sl1.20_control": summary(controls[method]),
        }
        report["fixed_control"][method] = summary(controls[method])
        for spec in specs:
            name = spec["name"]
            rows_for = results[(method, name)]
            report["adaptive_strategies"][f"{method}__{name}"] = {
                "entry_method": method,
                "parameters": {k: v for k, v in spec.items() if k != "name"},
                "overall": summary(rows_for),
                "by_month": {m: summary([r for r in rows_for if month_of(r["signal_time"]) == m]) for m in months},
                "train_aug_oct": summary([r for r in rows_for if month_of(r["signal_time"]) in ("2026-08", "2026-09", "2026-10")]),
                "holdout_nov": summary([r for r in rows_for if month_of(r["signal_time"]) == "2026-11"]),
            }

    # Select the full entry+exit pair on Aug-Oct only. November is held aside.
    ranked = []
    for key, obj in report["adaptive_strategies"].items():
        tr = obj["train_aug_oct"]
        if tr.get("trades", 0) >= 500 and tr.get("profit_factor") is not None:
            ranked.append((float(tr["mean_net_pct"]), float(tr["profit_factor"]), key))
    ranked.sort(reverse=True)
    selected = ranked[0][2] if ranked else None
    report["training_only_ranking"] = [
        {"candidate": key, "train_mean_net_pct": mean, "train_profit_factor": pf}
        for mean, pf, key in ranked
    ]
    report["selected_on_aug_oct_only"] = selected
    if selected:
        report["final_november_holdout"] = report["adaptive_strategies"][selected]["holdout_nov"]
        hold = report["final_november_holdout"]
        report["decision"] = ("PASS_RESEARCH_ONLY" if hold.get("trades", 0) >= 100
                              and hold.get("mean_net_pct", -999) > 0
                              and (hold.get("profit_factor") or 0) > 1.0
                              else "NO_TRADE_NOT_VALIDATED")
    else:
        report["final_november_holdout"] = {"trades": 0}
        report["decision"] = "NO_TRADE_NOT_VALIDATED"

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "v29-adaptive-exit-experiments.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    fields = ["signal_time", "entry_time", "symbol", "side", "entry_method", "scanner_rank", "entry_fill", "entry_drift_pct",
              "confirmation_wait_minutes", "confirmation_type", "strategy", "outcome", "net_pct", "exit_fill", "exit_minute",
              "initial_structure_stop", "initial_structure_risk_pct", "touch_0.30_before_exit_diagnostic",
              "mae_active_pct", "mfe_active_pct", "same_bar_stop_ambiguity"]
    with (OUT / "v29-adaptive-exit-trades.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for values in results.values():
            writer.writerows(values)

    md = [
        "# SPLED V2.9 — Causal Adaptive Entry / Exit Research", "",
        "The V2.9 top-ranked scanner candidates are recorded at signal close, before any later 5m confirmation. Immediate entry is the next 1m open. The alternative waits for a completed 1m retest/reclaim or continuation and enters at the following 1m open. Adaptive candidates have no fixed percentage stop or take-profit. Initial invalidation is the recent 1m swing plus an ATR-derived buffer; trailing/momentum variants exit on changed market structure. The existing 60m horizon is only a maximum time cap. +0.30% is a diagnostic, never an exit condition.", "",
        f"- Raw causal scanner candidates: {len(cohort)}",
        f"- Checksum-verified daily archives: {checksum_ok}/{len(requested)}", "",
        "## Entry methods", "",
        "| Method | Candidates | Executed after cooldown | Fixed control mean net | Fixed control PF |",
        "|---|---:|---:|---:|---:|",
    ]
    for method in entry_methods:
        m = report["entry_methods"][method]
        ctl = m["fixed_tp0.30_sl1.20_control"]
        md.append(f"| {method} | {m['candidates_seen']} | {m['executed_entries_after_60m_symbol_cooldown']} | {ctl.get('mean_net_pct')}% | {ctl.get('profit_factor')} |")
    md += ["", "## Adaptive experiment variants", "",
           "| Entry / Exit | Train trades | Train mean net | Train PF | Nov trades | Nov mean net | Nov PF |",
           "|---|---:|---:|---:|---:|---:|---:|"]
    for key, obj in report["adaptive_strategies"].items():
        a, b = obj["train_aug_oct"], obj["holdout_nov"]
        md.append(f"| {key} | {a.get('trades', 0)} | {a.get('mean_net_pct')}% | {a.get('profit_factor')} | {b.get('trades', 0)} | {b.get('mean_net_pct')}% | {b.get('profit_factor')} |")
    md += ["", f"## Selected using Aug-Oct only: {selected}", "",
           f"## Locked November holdout decision: {report['decision']}", "",
           "## Caveats", "",
           "- November is chronological for these exact entry/exit candidates, but it has been viewed in prior V2.9 research; it is not a never-viewed market period.",
           "- OHLC bars cannot reveal the exact path inside a minute. Stops are checked conservatively; EMA exit signals execute at the next 1m open.",
           "- Raw candidates are the existing scanner top-seven after signal-time technical ranking; this test is causal but still conditional on the V2.9 scanner and November-end universe.",
           "- Funding, liquidation, spread changes, order-book depth, impact, portfolio slot limits and correlation are not simulated.",
           "- Historical paper-replay results do not guarantee live fills. Main/V2.9 production engine and APK remain untouched."]
    (OUT / "v29-adaptive-exit-experiments.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md), flush=True)


if __name__ == "__main__":
    main()
