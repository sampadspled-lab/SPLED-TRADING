#!/usr/bin/env python3
"""Matched 1m execution study for the isolated SPLED V2.9 entry replay."""
import concurrent.futures as cf
import csv
import datetime as dt
import hashlib
import json
import math
import urllib.error
import zipfile
from pathlib import Path

import numpy as np
import v29_atr1_entry_confirmation as base

ROOT = Path(".")
TRADE_CSV = ROOT / "results" / "v29-entry-micro-confirm-5m-trades.csv"
OUT = ROOT / "results"
BAR_15M = 900000
BAR_1M = 60000
SLIP = base.ENTRY_SLIPPAGE
FEE = base.ENTRY_FEE
TARGET_PCT = 0.30
BASE_STOP_PCT = 1.20
STOP_SWEEP = (0.45, 0.60, 0.75, 0.90, 1.20, 1.50, 1.80)


def fetch_day(symbol: str, day: str):
    name = f"{symbol}-1m-{day}.zip"
    url = f"{base.ARCHIVE}/data/futures/um/daily/klines/{symbol}/1m/{name}"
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


def simulate_exit(rows, entry_index, side, fill, stop_pct=BASE_STOP_PCT, target_pct=TARGET_PCT):
    """60 x 1m OHLC replay. A same-minute TP/SL collision is conservatively SL-first."""
    if rows is None or entry_index < 0 or entry_index + 60 > len(rows) or fill <= 0:
        return None
    bars = rows[entry_index:entry_index + 60]
    expected = int(bars[0, 0]) + np.arange(60, dtype=np.int64) * BAR_1M
    if len(bars) != 60 or not np.array_equal(bars[:, 0].astype(np.int64), expected):
        return None

    is_long = side == "LONG"
    stop = fill * (1 - stop_pct / 100 if is_long else 1 + stop_pct / 100)
    target = fill * (1 + target_pct / 100 if is_long else 1 - target_pct / 100)
    outcome, event_index, ambiguous = "TIME_EXIT", None, False
    exit_reference = float(bars[-1, 4])
    for i, bar in enumerate(bars):
        high, low = float(bar[2]), float(bar[3])
        target_hit = high >= target if is_long else low <= target
        stop_hit = low <= stop if is_long else high >= stop
        if target_hit and stop_hit:
            outcome, event_index, ambiguous, exit_reference = "SAME_1M_BAR_STOP", i, True, stop
            break
        if stop_hit:
            outcome, event_index, exit_reference = "STOP", i, stop
            break
        if target_hit:
            outcome, event_index, exit_reference = "TARGET", i, target
            break

    active = bars[:event_index + 1] if event_index is not None else bars
    # This deliberately ignores stop ordering; it is the metric comparable to the old gross-touch statistic.
    gross_touch = any(
        (float(bar[2]) >= fill * 1.003 if is_long else float(bar[3]) <= fill * 0.997)
        for bar in bars
    )
    if outcome == "TARGET":
        touch_before_stop = True
    elif event_index is not None:
        touch_before_stop = any(
            (float(bar[2]) >= fill * 1.003 if is_long else float(bar[3]) <= fill * 0.997)
            for bar in bars[:event_index]
        )
    else:
        touch_before_stop = gross_touch

    def favourable(bar, pct):
        return float(bar[2]) >= fill * (1 + pct / 100) if is_long else float(bar[3]) <= fill * (1 - pct / 100)

    def adverse(bar, pct):
        return float(bar[3]) <= fill * (1 - pct / 100) if is_long else float(bar[2]) >= fill * (1 + pct / 100)

    first_direction = "NO_0.20_TOUCH"
    for bar in active:
        fav, adv = favourable(bar, 0.20), adverse(bar, 0.20)
        if fav and adv:
            first_direction = "SAME_1M_BAR_AMBIGUOUS"
            break
        if adv:
            first_direction = "ADVERSE_FIRST"
            break
        if fav:
            first_direction = "FAVOURABLE_FIRST"
            break

    mae = (max(0.0, (fill - min(float(x[3]) for x in active)) / fill * 100)
           if is_long else max(0.0, (max(float(x[2]) for x in active) - fill) / fill * 100))
    mfe = (max(0.0, (max(float(x[2]) for x in active) - fill) / fill * 100)
           if is_long else max(0.0, (fill - min(float(x[3]) for x in active)) / fill * 100))
    exit_fill = exit_reference * (1 - SLIP if is_long else 1 + SLIP)
    gross_return = (exit_fill / fill - 1) * 100 if is_long else (fill / exit_fill - 1) * 100
    fees = FEE * 100 + (exit_fill / fill) * FEE * 100
    return {
        "outcome": outcome,
        "target_first": int(outcome == "TARGET"),
        "sl_first": int(outcome in ("STOP", "SAME_1M_BAR_STOP")),
        "same_1m_bar_ambiguous": int(ambiguous),
        "time_exit": int(outcome == "TIME_EXIT"),
        "gross_touch_0.30_any": int(gross_touch),
        "touch_0.30_before_sl": int(touch_before_stop),
        "first_direction_0.20": first_direction,
        "mae_active_pct": round(mae, 5),
        "mfe_active_pct": round(mfe, 5),
        "net_pct": round(gross_return - fees, 6),
    }


def summarise(rows):
    n = len(rows)
    if not n:
        return {"trades": 0}
    nets = [float(row["net_pct"]) for row in rows]
    gains = sum(value for value in nets if value > 0)
    losses = -sum(value for value in nets if value < 0)
    target = sum(int(row["target_first"]) for row in rows)
    stops = sum(int(row["sl_first"]) for row in rows)
    time_exits = sum(int(row["time_exit"]) for row in rows)
    gross = sum(int(row["gross_touch_0.30_any"]) for row in rows)
    sl_aware = sum(int(row["touch_0.30_before_sl"]) for row in rows)
    ambiguous = sum(int(row["same_1m_bar_ambiguous"]) for row in rows)
    labels = ("FAVOURABLE_FIRST", "ADVERSE_FIRST", "SAME_1M_BAR_AMBIGUOUS", "NO_0.20_TOUCH")
    directions = {label: sum(row["first_direction_0.20"] == label for row in rows) for label in labels}
    return {
        "trades": n,
        "target_first": target, "target_first_pct": round(100 * target / n, 2),
        "sl_first": stops, "sl_first_pct": round(100 * stops / n, 2),
        "time_exit": time_exits, "time_exit_pct": round(100 * time_exits / n, 2),
        "same_1m_bar_ambiguous": ambiguous, "same_1m_bar_ambiguous_pct": round(100 * ambiguous / n, 2),
        "gross_touch_0.30_60m_ignoring_sl": gross,
        "gross_touch_0.30_60m_pct": round(100 * gross / n, 2),
        "touch_0.30_before_sl": sl_aware,
        "touch_0.30_before_sl_pct": round(100 * sl_aware / n, 2),
        "mean_net_per_trade_pct": round(sum(nets) / n, 4),
        "median_net_per_trade_pct": round(float(np.median(nets)), 4),
        "profit_factor": round(gains / losses, 3) if losses > 0 else None,
        "net_positive_trades": sum(value > 0 for value in nets),
        "first_direction_0.20_counts": directions,
        "adverse_first_0.20_pct": round(100 * directions["ADVERSE_FIRST"] / n, 2),
        "same_1m_bar_direction_ambiguous_pct": round(100 * directions["SAME_1M_BAR_AMBIGUOUS"] / n, 2),
        "MAE_active_median_pct": round(float(np.median([float(row["mae_active_pct"]) for row in rows])), 4),
        "MFE_active_median_pct": round(float(np.median([float(row["mfe_active_pct"]) for row in rows])), 4),
    }


def load_trade_cohort():
    if not TRADE_CSV.exists():
        raise FileNotFoundError(f"Missing base replay ledger: {TRADE_CSV}")
    with TRADE_CSV.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def main():
    trades = load_trade_cohort()
    if len(trades) < 400:
        raise RuntimeError(f"Need at least 400 accepted signal records; found {len(trades)}")

    requested = set()
    for row in trades:
        start = int(row["signal_time"]) + BAR_15M
        end = start + 65 * BAR_1M
        day = dt.datetime.fromtimestamp(start / 1000, dt.timezone.utc).date()
        final_day = dt.datetime.fromtimestamp(end / 1000, dt.timezone.utc).date()
        while day <= final_day:
            requested.add((row["symbol"], day.isoformat()))
            day += dt.timedelta(days=1)

    print(f"Matched 1m study: {len(trades)} 15m signals; {len(requested)} symbol-day archives.", flush=True)
    day_data, missing = {}, {}
    checksum_ok = 0
    with cf.ThreadPoolExecutor(max_workers=32) as pool:
        futures = {pool.submit(fetch_day, symbol, day): (symbol, day) for symbol, day in sorted(requested)}
        completed = 0
        for future in cf.as_completed(futures):
            key = futures[future]
            arr, valid_checksum, error = future.result()
            if len(arr):
                day_data[key] = arr
                checksum_ok += int(valid_checksum)
            elif error:
                missing[key] = error
            completed += 1
            if completed % 500 == 0:
                print(f"1m archive fetch {completed}/{len(requested)}; checksum ok={checksum_ok}; missing={len(missing)}", flush=True)

    grouped = {}
    for (symbol, _day), arr in day_data.items():
        grouped.setdefault(symbol, []).append(arr)
    market, timestamps = {}, {}
    for symbol, chunks in grouped.items():
        arr = np.vstack(chunks)
        arr = arr[np.argsort(arr[:, 0])]
        arr = arr[np.concatenate(([True], np.diff(arr[:, 0]) > 0))]
        market[symbol] = arr
        timestamps[symbol] = arr[:, 0].astype(np.int64)

    baseline_rows, confirmed_rows, comparison_rows = [], [], []
    rejects = {}
    for row in trades:
        symbol = row["symbol"]
        if symbol not in market:
            rejects["NO_1M_DATA"] = rejects.get("NO_1M_DATA", 0) + 1
            continue
        rows = market[symbol]
        ts = timestamps[symbol]
        signal_time = int(row["signal_time"])
        first_minute = signal_time + BAR_15M
        idx0 = int(np.searchsorted(ts, first_minute))
        if idx0 >= len(ts) or int(ts[idx0]) != first_minute:
            rejects["MISSING_BASELINE_1M_OPEN"] = rejects.get("MISSING_BASELINE_1M_OPEN", 0) + 1
            continue

        is_long = row["side"] == "LONG"
        baseline_open = float(rows[idx0, 1])
        baseline_fill = baseline_open * (1 + SLIP if is_long else 1 - SLIP)
        baseline = simulate_exit(rows, idx0, row["side"], baseline_fill)
        if baseline is None:
            rejects["BASELINE_MISSING_60M_WINDOW"] = rejects.get("BASELINE_MISSING_60M_WINDOW", 0) + 1
            continue
        baseline_row = {
            "signal_time": signal_time, "entry_time": first_minute, "symbol": symbol,
            "side": row["side"], "entry_fill": baseline_fill, "entry_method": "NEXT_1M_OPEN",
            **baseline,
        }
        baseline_rows.append(baseline_row)

        signal_close = float(row["signal_close"])
        structure_level = float(row["retest_level"])
        atr_abs = signal_close * float(row["atr_pct_15m"]) / 100.0
        picked = None
        # A candle is only inspected after it has closed; fill uses the following 1m open.
        for wait in range(5):
            candle_index = idx0 + wait
            if candle_index >= len(rows) or int(rows[candle_index, 0]) != first_minute + wait * BAR_1M:
                break
            candle = rows[candle_index]
            op, high, low, close = map(float, (candle[1], candle[2], candle[3], candle[4]))
            span = high - low
            if span <= 0 or close <= 0:
                continue
            body = abs(close - op) / span
            close_location = (close - low) / span
            drift = (close / signal_close - 1) * 100
            if abs(drift) > 0.40:
                continue

            if is_long:
                invalidated = close < structure_level - 0.45 * atr_abs
                retest = (
                    low <= structure_level + 0.40 * atr_abs
                    and low >= structure_level - 0.45 * atr_abs
                    and close > structure_level and close > op and close_location >= 0.55
                )
                continuation = close > signal_close and close > op and body >= 0.30 and close_location >= 0.62
            else:
                invalidated = close > structure_level + 0.45 * atr_abs
                retest = (
                    high >= structure_level - 0.40 * atr_abs
                    and high <= structure_level + 0.45 * atr_abs
                    and close < structure_level and close < op and close_location <= 0.45
                )
                continuation = close < signal_close and close < op and body >= 0.30 and close_location <= 0.38

            if invalidated:
                continue
            if retest or continuation:
                entry_index = candle_index + 1
                if entry_index >= len(rows) or int(rows[entry_index, 0]) != int(candle[0]) + BAR_1M:
                    continue
                picked = (
                    entry_index, wait + 1,
                    "RETEST_RECLAIM" if retest else "MOMENTUM_CONTINUATION",
                    body, close_location, drift, float(candle[5])
                )
                break

        confirmed_row = None
        if picked is not None:
            entry_index, wait, kind, body, location, drift, volume = picked
            entry_open = float(rows[entry_index, 1])
            entry_fill = entry_open * (1 + SLIP if is_long else 1 - SLIP)
            confirmed = simulate_exit(rows, entry_index, row["side"], entry_fill)
            if confirmed is not None:
                confirmed_row = {
                    "signal_time": signal_time, "entry_time": int(rows[entry_index, 0]),
                    "symbol": symbol, "side": row["side"], "entry_fill": entry_fill,
                    "entry_method": "ONE_MINUTE_CONFIRM", "confirmation_wait_minutes": wait,
                    "confirmation_type": kind, "confirmation_body_ratio": round(body, 4),
                    "confirmation_close_location": round(location, 4),
                    "entry_drift_pct": round(drift, 5), "confirmation_volume": volume,
                    **confirmed,
                }
                confirmed_rows.append(confirmed_row)
            else:
                rejects["CONFIRMATION_MISSING_60M_WINDOW"] = rejects.get("CONFIRMATION_MISSING_60M_WINDOW", 0) + 1
        else:
            rejects["NO_1M_PRICE_CONFIRMATION"] = rejects.get("NO_1M_PRICE_CONFIRMATION", 0) + 1

        comparison_rows.append({
            "signal_time": signal_time, "symbol": symbol, "side": row["side"],
            "v4_5m_outcome": row["outcome"], "v4_5m_net_pct": row["net_pct"],
            "next_1m_open_outcome": baseline["outcome"],
            "next_1m_open_gross_touch03": baseline["gross_touch_0.30_any"],
            "next_1m_open_target_before_sl": baseline["touch_0.30_before_sl"],
            "next_1m_open_net_pct": baseline["net_pct"],
            "one_minute_confirmation": int(confirmed_row is not None),
            "one_minute_outcome": confirmed_row["outcome"] if confirmed_row else None,
            "one_minute_gross_touch03": confirmed_row["gross_touch_0.30_any"] if confirmed_row else None,
            "one_minute_target_before_sl": confirmed_row["touch_0.30_before_sl"] if confirmed_row else None,
            "one_minute_net_pct": confirmed_row["net_pct"] if confirmed_row else None,
            "confirmation_type": confirmed_row["confirmation_type"] if confirmed_row else None,
            "confirmation_wait_minutes": confirmed_row["confirmation_wait_minutes"] if confirmed_row else None,
        })

    def month_filter(rows, months):
        return [
            row for row in rows
            if dt.datetime.fromtimestamp(int(row["signal_time"]) / 1000, dt.timezone.utc).strftime("%Y-%m") in months
        ]

    train_months = ("2026-08", "2026-09", "2026-10")
    holdout_months = ("2026-11",)
    stop_sweep = {}
    for stop_pct in STOP_SWEEP:
        subset = []
        for row in confirmed_rows:
            rows = market[row["symbol"]]
            ix = int(np.searchsorted(timestamps[row["symbol"]], int(row["entry_time"])))
            if ix >= len(rows) or int(rows[ix, 0]) != int(row["entry_time"]):
                continue
            res = simulate_exit(rows, ix, row["side"], float(row["entry_fill"]), stop_pct, TARGET_PCT)
            if res is not None:
                subset.append(res)
        stop_sweep[f"SL_{stop_pct:.2f}"] = summarise(subset)

    report = {
        "methodology": "Matched cohort from the 5m-confirmed V2.9 replay. Control enters at the first 1m open after the 15m signal closes. Alternative inspects up to five completed 1m candles for a held retest/reclaim or continuation, then fills at the next 1m open.",
        "matched_signal_count": len(trades),
        "baseline_executable_entries": len(baseline_rows),
        "one_minute_confirmed_entries": len(confirmed_rows),
        "one_minute_confirmation_rejections": rejects,
        "overall": {
            "next_1m_open": summarise(baseline_rows),
            "one_minute_confirmed": summarise(confirmed_rows),
        },
        "train_aug_oct": {
            "next_1m_open": summarise(month_filter(baseline_rows, train_months)),
            "one_minute_confirmed": summarise(month_filter(confirmed_rows, train_months)),
        },
        "holdout_nov": {
            "next_1m_open": summarise(month_filter(baseline_rows, holdout_months)),
            "one_minute_confirmed": summarise(month_filter(confirmed_rows, holdout_months)),
        },
        "one_minute_confirm_stop_sweep": stop_sweep,
        "data": {
            "symbol_day_archives_requested": len(requested),
            "checksum_verified_1m_daily_archives": checksum_ok,
            "symbols_with_1m_data": len(market),
            "missing_or_failed_1m_daily_archives": len(missing),
            "missing_archive_sample": [
                {"symbol": symbol, "day": day, "reason": reason}
                for (symbol, day), reason in list(missing.items())[:20]
            ],
        },
        "limitations": [
            "The 1m study is run on the same signal cohort that passed the prior 5m confirmation, so it compares entry methods conditionally rather than recalculating the full scanner universe.",
            "Gross 0.30% touch ignores stop sequencing and is not a win rate; SL-aware target-first is reported separately.",
            "1m OHLC cannot resolve order inside a minute; same-minute TP/SL collisions are counted SL-first.",
            "Universe selection by November-end quote volume retains survivorship/look-ahead bias.",
            "Funding, liquidation, portfolio concurrency, cross-coin correlation and market impact are not simulated.",
        ],
    }
    OUT.mkdir(exist_ok=True)
    (OUT / "v29-entry-1m-comparison.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (OUT / "v29-entry-1m-comparison.md").write_text(render_markdown(report), encoding="utf-8")
    csv_path = OUT / "v29-entry-1m-matched-comparison.csv"
    if comparison_rows:
        with csv_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(comparison_rows[0]))
            writer.writeheader()
            writer.writerows(comparison_rows)
    print((OUT / "v29-entry-1m-comparison.md").read_text(encoding="utf-8"), flush=True)


def render_markdown(report):
    lines = [
        "# SPLED V2.9 — Matched 1m Entry Comparison",
        "",
        report["methodology"],
        "",
        f"- Matched V2.9 accepted signals: {report['matched_signal_count']}",
        f"- Executable next-1m-open entries: {report['baseline_executable_entries']}",
        f"- One-minute-confirmed entries: {report['one_minute_confirmed_entries']}",
        "",
        "## Overall",
        "",
        "| Entry method | Trades | Gross +0.30 touch | +0.30 before SL | SL first | Time exit | Mean net | PF |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for label, key in (("Next 1m open", "next_1m_open"), ("1m confirmation", "one_minute_confirmed")):
        m = report["overall"][key]
        lines.append(
            f"| {label} | {m.get('trades',0)} | {m.get('gross_touch_0.30_60m_pct',0)}% | "
            f"{m.get('touch_0.30_before_sl_pct',0)}% | {m.get('sl_first_pct',0)}% | "
            f"{m.get('time_exit_pct',0)}% | {m.get('mean_net_per_trade_pct',0)}% | {m.get('profit_factor')} |"
        )
    lines += [
        "",
        "## Train Aug-Oct versus November holdout",
        "",
        "| Cohort / method | Trades | Gross touch | +0.30 before SL | SL first | Mean net | PF |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for cohort_name in ("train_aug_oct", "holdout_nov"):
        for label, key in (("Next 1m open", "next_1m_open"), ("1m confirmation", "one_minute_confirmed")):
            m = report[cohort_name][key]
            lines.append(
                f"| {cohort_name} / {label} | {m.get('trades',0)} | {m.get('gross_touch_0.30_60m_pct',0)}% | "
                f"{m.get('touch_0.30_before_sl_pct',0)}% | {m.get('sl_first_pct',0)}% | "
                f"{m.get('mean_net_per_trade_pct',0)}% | {m.get('profit_factor')} |"
            )
    lines += [
        "",
        "## One-minute confirmation stop sweep",
        "",
        "| Stop | Trades | Target first | SL first | Mean net | PF |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for stop, metrics in report["one_minute_confirm_stop_sweep"].items():
        lines.append(
            f"| {stop} | {metrics.get('trades',0)} | {metrics.get('target_first_pct',0)}% | "
            f"{metrics.get('sl_first_pct',0)}% | {metrics.get('mean_net_per_trade_pct',0)}% | "
            f"{metrics.get('profit_factor')} |"
        )
    lines += [
        "",
        "## 1m confirmation rejection counts",
        "",
    ]
    lines += [f"- {key}: {count}" for key, count in sorted(report["one_minute_confirmation_rejections"].items())]
    lines += [
        "",
        "## Caveats",
        "",
    ]
    lines += [f"- {text}" for text in report["limitations"]]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
