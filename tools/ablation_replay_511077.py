#!/usr/bin/env python3
"""Controlled ablation study for the exact SPLED run-511077 strategy.

A/B/C/D/E all use the same frozen 185-symbol discovery universe, same 97-day
entry window and same complete-history symbols. Only entry admission/exit
management changes between variants. Market history comes from Binance Vision
USD-M 1m klines. Entries are approximated at the first next-minute open after
the second closed-candle confirmation; 1m OHLC does not reveal aggTrade order.
"""
import csv, io, json, math, os, time, zipfile, hashlib
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from collections import defaultdict
import requests

ROOT = Path(".")
CACHE = ROOT / "replay-data" / "cache"
OUT = ROOT / "reports"
CACHE.mkdir(parents=True, exist_ok=True)
OUT.mkdir(parents=True, exist_ok=True)

START = int(datetime(2026, 9, 2, tzinfo=timezone.utc).timestamp() * 1000)
END = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp() * 1000)
FOLLOW_END = int(datetime(2026, 12, 8, tzinfo=timezone.utc).timestamp() * 1000)
MONTHS = ["2026-09", "2026-10", "2026-11"]
FOLLOW_DAYS = [f"2026-12-{d:02d}" for d in range(1, 8)]
EXPECTED_CANDLES = 98 * 1440
ATR_MIN_PCT = 0.80
VOLUME_RATIO_MIN = 1.50
MAX_STOP_PCT = 1.50
TARGET_PCT = 0.50
COOLDOWN_MS = 15 * 60_000
MAX_HOLD_BARS = 168 * 60
FEE_PER_SIDE_PCT = 0.075
SLIPPAGE_PER_SIDE_PCT = 0.020
ROUND_TRIP_COST_PCT = 2 * (FEE_PER_SIDE_PCT + SLIPPAGE_PER_SIDE_PCT)
STOP_ATR_MIN = 0.90
PROTECTED_NET_BUFFER_PCT = 0.02
# Round-trip cost is 0.19%; a +0.21% protected stop nominally leaves +0.02% net.
PROTECTED_STOP_GROSS_PCT = ROUND_TRIP_COST_PCT + PROTECTED_NET_BUFFER_PCT
D_BODY_MIN = 0.35
D_CLOSE_LOCATION_MIN = 0.60
D_OPPOSING_WICK_MAX = 0.40
D_RECLAIM_EXTENSION_ATR_MIN = 0.10

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "SPLED-Run511077-Experiment-Replay/1.0"})

def utc(ts):
    return datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")

def get_symbols():
    return json.loads(Path("tests/fixtures/run511077_universe.json").read_text(encoding="utf-8"))

def archive_url(symbol, period, daily=False):
    if daily:
        return f"https://data.binance.vision/data/futures/um/daily/klines/{symbol}/1m/{symbol}-1m-{period}.zip"
    return f"https://data.binance.vision/data/futures/um/monthly/klines/{symbol}/1m/{symbol}-1m-{period}.zip"

def download_one(item):
    symbol, period, daily = item
    dest = CACHE / f"{symbol}-{period}.zip"
    if dest.exists() and dest.stat().st_size > 100:
        return symbol, period, True, ""
    url = archive_url(symbol, period, daily)
    for attempt in range(5):
        try:
            response = SESSION.get(url, timeout=(20, 120))
            if response.status_code == 404:
                return symbol, period, False, "404 archive missing"
            response.raise_for_status()
            if len(response.content) < 100:
                raise RuntimeError("archive too small")
            dest.write_bytes(response.content)
            return symbol, period, True, ""
        except Exception as exc:
            if attempt == 4:
                return symbol, period, False, str(exc)[:200]
            time.sleep(1.5 * (attempt + 1))
    return symbol, period, False, "unknown download error"

def parse_zip(path, lower, upper):
    result = []
    with zipfile.ZipFile(path) as zf:
        names = [name for name in zf.namelist() if name.lower().endswith(".csv")]
        if not names:
            return result
        with zf.open(names[0]) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8")
            for row in csv.reader(text):
                if len(row) < 8:
                    continue
                try:
                    open_time = int(float(row[0]))
                    if open_time < lower or open_time >= upper:
                        continue
                    op, high, low, close = map(float, row[1:5])
                    quote_volume = float(row[7])
                    close_time = int(float(row[6]))
                    vals = (op, high, low, close, quote_volume)
                    if not all(math.isfinite(v) for v in vals) or min(op, high, low, close) <= 0:
                        continue
                    result.append((open_time, close_time, op, high, low, close, quote_volume))
                except (ValueError, TypeError, IndexError):
                    continue
    return result

def atr14(candles, i):
    total = 0.0
    for j in range(i - 13, i + 1):
        previous_close = candles[j - 1][5]
        total += max(candles[j][3] - candles[j][4],
                     abs(candles[j][3] - previous_close),
                     abs(candles[j][4] - previous_close))
    value = total / 14.0
    return value if math.isfinite(value) and value > 0 else None

def volume_ratio(candles, i):
    if i < 59:
        return None
    current = sum(candles[j][6] for j in range(i - 4, i + 1))
    previous_blocks = [
        sum(candles[i - 59 + block * 5 + k][6] for k in range(5))
        for block in range(11)
    ]
    average = sum(previous_blocks) / len(previous_blocks)
    return current / average if average > 0 else None

def candle_quality(candle, side):
    _, _, op, high, low, close, _ = candle
    width = high - low
    if width <= 0:
        return {"directional_body": 0.0, "close_location": 0.0, "opposing_wick": 1.0}
    if side == "LONG":
        body = (close - op) / width
        close_location = (close - low) / width
        opposing_wick = (high - max(op, close)) / width
    else:
        body = (op - close) / width
        close_location = (high - close) / width
        opposing_wick = (min(op, close) - low) / width
    return {
        "directional_body": max(0.0, body),
        "close_location": max(0.0, min(1.0, close_location)),
        "opposing_wick": max(0.0, min(1.0, opposing_wick)),
    }

def make_signal(symbol, candles, setup, confirm_i, entry_i):
    entry = candles[entry_i][2]
    atr = setup["atr"]
    atr_pct = atr / entry * 100.0
    if atr_pct < ATR_MIN_PCT:
        return None
    last_three = candles[confirm_i - 2:confirm_i + 1]
    if setup["side"] == "LONG":
        stop = min(row[4] for row in last_three) - 0.10 * atr
        if stop >= entry:
            return None
        target = entry * (1 + TARGET_PCT / 100.0)
        checkpoint = entry * 1.003
        protected_stop = entry * (1 + PROTECTED_STOP_GROSS_PCT / 100.0)
        reclaim_extension = (candles[confirm_i][5] - setup["reference"]) / atr
    else:
        stop = max(row[3] for row in last_three) + 0.10 * atr
        if stop <= entry:
            return None
        target = entry * (1 - TARGET_PCT / 100.0)
        checkpoint = entry * 0.997
        protected_stop = entry * (1 - PROTECTED_STOP_GROSS_PCT / 100.0)
        reclaim_extension = (setup["reference"] - candles[confirm_i][5]) / atr
    stop_pct = abs(entry - stop) / entry * 100.0
    if stop_pct > MAX_STOP_PCT:
        return None
    conf1 = candle_quality(candles[setup["setup_i"] + 1], setup["side"])
    conf2 = candle_quality(candles[setup["setup_i"] + 2], setup["side"])
    body_ok = all(x["directional_body"] >= D_BODY_MIN for x in (conf1, conf2))
    close_ok = all(x["close_location"] >= D_CLOSE_LOCATION_MIN for x in (conf1, conf2))
    wick_ok = all(x["opposing_wick"] <= D_OPPOSING_WICK_MAX for x in (conf1, conf2))
    extension_ok = reclaim_extension >= D_RECLAIM_EXTENSION_ATR_MIN
    signal = {
        "symbol": symbol,
        "side": setup["side"],
        "setup_time": candles[setup["setup_i"]][0],
        "entry_time": candles[entry_i][0],
        "entry": entry,
        "stop": stop,
        "target": target,
        "checkpoint03": checkpoint,
        "protected_stop": protected_stop,
        "atr_pct": atr_pct,
        "volume_ratio": setup["volume_ratio"],
        "stop_pct": stop_pct,
        "stop_atr_ratio": stop_pct / atr_pct if atr_pct > 0 else 0.0,
        "confirmation_1_body": conf1["directional_body"],
        "confirmation_1_close_location": conf1["close_location"],
        "confirmation_1_opposing_wick": conf1["opposing_wick"],
        "confirmation_2_body": conf2["directional_body"],
        "confirmation_2_close_location": conf2["close_location"],
        "confirmation_2_opposing_wick": conf2["opposing_wick"],
        "reclaim_extension_atr": reclaim_extension,
        "D_body_ok": body_ok,
        "D_close_ok": close_ok,
        "D_wick_ok": wick_ok,
        "D_extension_ok": extension_ok,
        "D_quality_ok": body_ok and close_ok and wick_ok and extension_ok,
        "_entry_i": entry_i,
    }
    return signal

def find_signals(symbol, candles):
    signals = []
    pending = None
    last_signal = {"LONG": None, "SHORT": None}
    for i in range(74, len(candles) - 1):
        t, close_time, op, high, low, close, qv = candles[i]
        if pending is not None:
            p = pending
            respects = low >= p["sweep"] if p["side"] == "LONG" else high <= p["sweep"]
            beyond = close > p["reference"] if p["side"] == "LONG" else close < p["reference"]
            if not (respects and beyond):
                pending = None
                continue
            p["confirm"] += 1
            p["last_confirmation_close_time"] = close_time
            if p["confirm"] < 2:
                continue
            entry_i = i + 1
            signal = make_signal(symbol, candles, p, i, entry_i)
            if signal is not None:
                signals.append(signal)
                last_signal[p["side"]] = candles[entry_i][0]
            pending = None
            continue

        previous_close = candles[i - 1][5]
        reference = candles[i - 74:i - 14]
        recent = candles[i - 14:i + 1]
        ref_low = min(row[4] for row in reference)
        ref_high = max(row[3] for row in reference)
        recent_low = min(row[4] for row in recent)
        recent_high = max(row[3] for row in recent)
        is_long = recent_low < ref_low and close > ref_low and previous_close <= ref_low
        is_short = recent_high > ref_high and close < ref_high and previous_close >= ref_high
        if is_long == is_short:
            continue
        side = "LONG" if is_long else "SHORT"
        last = last_signal[side]
        if last is not None and close_time - last < COOLDOWN_MS:
            continue
        atr = atr14(candles, i)
        vr = volume_ratio(candles, i)
        if atr is None or vr is None or vr < VOLUME_RATIO_MIN:
            continue
        sweep = recent_low if is_long else recent_high
        pending = {
            "side": side,
            "reference": ref_low if is_long else ref_high,
            "sweep": sweep,
            "atr": atr,
            "volume_ratio": vr,
            "setup_i": i,
            "confirm": 0,
            "last_confirmation_close_time": close_time,
        }
    return signals

def recover_after_sl(candles, signal, stop_i, minutes):
    entry = signal["entry"]
    side = signal["side"]
    level = entry * (1.003 if side == "LONG" else 0.997)
    end = min(len(candles), stop_i + minutes + 1)
    for j in range(stop_i + 1, end):
        high, low = candles[j][3], candles[j][4]
        if (high >= level) if side == "LONG" else (low <= level):
            return True
    return False

def simulate(candles, signal, protect_checkpoint=False):
    start_i = signal["_entry_i"]
    entry, stop, target = signal["entry"], signal["stop"], signal["target"]
    side = signal["side"]
    protected_stop = signal["protected_stop"]
    active_protection = False
    checkpoint_seen = False
    original_sl_i = None
    protected_exit_i = None
    exit_i = None
    exit_type = "UNRESOLVED"
    exit_price = candles[min(len(candles) - 1, start_i + MAX_HOLD_BARS)][5]
    last_i = min(len(candles) - 1, start_i + MAX_HOLD_BARS)
    for j in range(start_i, last_i + 1):
        high, low = candles[j][3], candles[j][4]
        active_stop = protected_stop if (protect_checkpoint and active_protection) else stop
        stop_hit = low <= active_stop if side == "LONG" else high >= active_stop
        target_hit = high >= target if side == "LONG" else low <= target
        checkpoint_hit = high >= signal["checkpoint03"] if side == "LONG" else low <= signal["checkpoint03"]

        # Conservative: if stop and target are both inside one 1m candle, stop wins.
        if stop_hit:
            exit_i = j
            exit_price = active_stop
            if active_protection:
                exit_type = "PROTECTED_EXIT"
                protected_exit_i = j
            else:
                exit_type = "ORIGINAL_SL"
                original_sl_i = j
            break
        if target_hit:
            checkpoint_seen = True
            exit_i = j
            exit_price = target
            exit_type = "TARGET"
            break
        if checkpoint_hit:
            checkpoint_seen = True
            if protect_checkpoint:
                # Protection starts on the next 1m candle; intrabar order is unknown.
                active_protection = True

    direction = 1.0 if side == "LONG" else -1.0
    gross_return_pct = ((exit_price - entry) / entry * 100.0) * direction
    net_return_pct = gross_return_pct - ROUND_TRIP_COST_PCT
    initial_risk_pct = signal["stop_pct"] + ROUND_TRIP_COST_PCT
    net_r = net_return_pct / initial_risk_pct if initial_risk_pct > 0 else 0.0
    result = {
        "exit_type": exit_type,
        "exit_time": candles[exit_i][0] if exit_i is not None else None,
        "exit_price": exit_price,
        "touch03_before_exit": checkpoint_seen,
        "gross_return_pct": gross_return_pct,
        "net_return_pct": net_return_pct,
        "net_R": net_r,
        "original_sl_index": original_sl_i,
        "protected_exit_index": protected_exit_i,
    }
    if original_sl_i is not None:
        for minutes in (15, 45, 60):
            result[f"recovery_{minutes}m"] = recover_after_sl(candles, signal, original_sl_i, minutes)
    else:
        for minutes in (15, 45, 60):
            result[f"recovery_{minutes}m"] = None
    return result

def wilson(successes, n, z=1.96):
    if n <= 0:
        return [None, None]
    p = successes / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    spread = z * math.sqrt((p * (1 - p) / n) + (z * z / (4 * n * n))) / den
    return [round((centre - spread) * 100, 2), round((centre + spread) * 100, 2)]

def summarize(rows, label):
    n = len(rows)
    original_sl = [r for r in rows if r["exit_type"] == "ORIGINAL_SL"]
    protected = [r for r in rows if r["exit_type"] == "PROTECTED_EXIT"]
    targets = [r for r in rows if r["exit_type"] == "TARGET"]
    touches = sum(bool(r["touch03_before_exit"]) for r in rows)
    unresolved = sum(r["exit_type"] == "UNRESOLVED" for r in rows)
    positive = [r["net_R"] for r in rows if r["net_R"] > 0]
    negative = [r["net_R"] for r in rows if r["net_R"] < 0]
    expectancy = sum(r["net_R"] for r in rows) / n if n else None
    pf = sum(positive) / abs(sum(negative)) if negative else None
    recovery = {}
    for minutes in (15, 45, 60):
        vals = [r[f"recovery_{minutes}m"] for r in original_sl if r[f"recovery_{minutes}m"] is not None]
        recovery[f"{minutes}m"] = {
            "count": sum(vals),
            "denominator": len(vals),
            "pct": round(100 * sum(vals) / len(vals), 2) if vals else None,
        }
    return {
        "variant": label,
        "signals": n,
        "signal_retention_pct_vs_baseline": None,
        "target_hit": len(targets),
        "target_hit_pct": round(100 * len(targets) / n, 2) if n else None,
        "touch_0_3_before_exit": touches,
        "touch_0_3_before_exit_pct": round(100 * touches / n, 2) if n else None,
        "original_full_sl": len(original_sl),
        "original_full_sl_pct": round(100 * len(original_sl) / n, 2) if n else None,
        "original_sl_rate_95ci_pct": wilson(len(original_sl), n),
        "protected_exits": len(protected),
        "protected_exit_pct": round(100 * len(protected) / n, 2) if n else None,
        "unresolved": unresolved,
        "avg_net_R": round(expectancy, 4) if expectancy is not None else None,
        "profit_factor_net_R": round(pf, 4) if pf is not None else None,
        "after_original_SL_recovery": recovery,
    }

def main():
    symbols = get_symbols()
    items = []
    for symbol in symbols:
        items.extend((symbol, month, False) for month in MONTHS)
        items.extend((symbol, day, True) for day in FOLLOW_DAYS)
    print(f"Frozen universe: {len(symbols)} symbols; downloading {len(items)} archive files", flush=True)
    statuses = []
    with ThreadPoolExecutor(max_workers=18) as pool:
        futures = [pool.submit(download_one, item) for item in items]
        for idx, future in enumerate(as_completed(futures), 1):
            statuses.append(future.result())
            if idx % 100 == 0 or idx == len(items):
                print(f"archives {idx}/{len(items)} finished", flush=True)
    failed = [s for s in statuses if not s[2]]
    (OUT / "download_status.json").write_text(json.dumps({
        "requested": len(items), "downloaded": len(items) - len(failed), "failed": failed
    }, indent=2))

    periods_by_symbol = defaultdict(list)
    for symbol, period, ok, _ in statuses:
        if ok:
            periods_by_symbol[symbol].append((period, period in FOLLOW_DAYS))

    all_signals = []
    per_symbol = []
    complete_symbols = []
    for idx, symbol in enumerate(symbols, 1):
        parts = []
        for period, daily in periods_by_symbol[symbol]:
            lower = START - 86_400_000 if not daily else END
            upper = END if not daily else FOLLOW_END
            path = CACHE / f"{symbol}-{period}.zip"
            if path.exists():
                try:
                    parts.extend(parse_zip(path, lower, upper))
                except Exception as exc:
                    print(f"parse warning {symbol} {period}: {exc}", flush=True)
                try:
                    path.unlink()
                except OSError:
                    pass
        parts.sort(key=lambda row: row[0])
        candles, seen = [], set()
        for row in parts:
            if row[0] not in seen:
                candles.append(row)
                seen.add(row[0])
        candles.sort(key=lambda row: row[0])
        continuous = len(candles) == EXPECTED_CANDLES and all(
            candles[k][0] - candles[k - 1][0] == 60_000 for k in range(1, len(candles))
        )
        if continuous:
            complete_symbols.append(symbol)
            generated = find_signals(symbol, candles)
            clean = [s for s in generated if START <= s["entry_time"] < FOLLOW_END]
            all_signals.extend((symbol, candles, signal) for signal in clean)
            per_symbol.append({
                "symbol": symbol, "candles": len(candles), "continuous": True,
                "generated_in_test_window": len(clean)
            })
        else:
            per_symbol.append({
                "symbol": symbol, "candles": len(candles), "continuous": False,
                "generated_in_test_window": 0
            })
        if idx % 25 == 0 or idx == len(symbols):
            print(f"symbols {idx}/{len(symbols)}; clean baseline candidates {len(all_signals)}", flush=True)

    # All variants share the exact same 418-ish baseline candidates and their
    # complete post-entry candle paths; only the admission/exit rule changes.
    variant_defs = {
        "A_BASELINE": lambda s: True,
        "B_STOP_ATR_090": lambda s: s["stop_atr_ratio"] >= STOP_ATR_MIN,
        "C_CHECKPOINT_PROTECT": lambda s: True,
        "D_CONFIRMATION_QUALITY": lambda s: s["D_quality_ok"],
        "E_COMBINED_B_C_D": lambda s: s["stop_atr_ratio"] >= STOP_ATR_MIN and s["D_quality_ok"],
    }
    variant_results = {}
    variant_rows = {}
    signal_output = []
    feature_rows = []
    for variant, accept in variant_defs.items():
        protect = variant in ("C_CHECKPOINT_PROTECT", "E_COMBINED_B_C_D")
        rows = []
        variant_signal_rows = []
        for symbol, candles, signal in all_signals:
            accepted = accept(signal)
            outcome = simulate(candles, signal, protect_checkpoint=protect) if accepted else None
            signal_row = {k: v for k, v in signal.items() if not k.startswith("_")}
            signal_row[f"{variant}_accepted"] = accepted
            if outcome is not None:
                for k, v in outcome.items():
                    if k not in ("original_sl_index", "protected_exit_index"):
                        signal_row[f"{variant}_{k}"] = v
                rows.append(outcome)
            variant_signal_rows.append(signal_row)
        summary = summarize(rows, variant)
        variant_results[variant] = summary
        variant_rows[variant] = rows
        print(f"{variant}: n={summary['signals']} SL={summary['original_full_sl_pct']}% TP={summary['target_hit_pct']}% protected={summary['protected_exits']}", flush=True)

    baseline_n = variant_results["A_BASELINE"]["signals"]
    for variant in variant_results:
        n = variant_results[variant]["signals"]
        variant_results[variant]["signal_retention_pct_vs_baseline"] = round(100 * n / baseline_n, 2) if baseline_n else None

    # Detailed candidate-level audit: base row plus all scenario outcomes.
    for symbol, candles, signal in all_signals:
        row = {k: v for k, v in signal.items() if not k.startswith("_")}
        for variant, accept in variant_defs.items():
            accepted = accept(signal)
            row[f"{variant}_accepted"] = accepted
            if accepted:
                outcome = simulate(candles, signal,
                    protect_checkpoint=(variant in ("C_CHECKPOINT_PROTECT", "E_COMBINED_B_C_D")))
                for key, value in outcome.items():
                    if key not in ("original_sl_index", "protected_exit_index"):
                        row[f"{variant}_{key}"] = value
        signal_output.append(row)

    for metric_name, predicate in [
        ("Stop_ATR_>=_0.90", lambda s: s["stop_atr_ratio"] >= STOP_ATR_MIN),
        ("Confirm_body_both_>=_0.35", lambda s: s["D_body_ok"]),
        ("Confirm_close_location_both_>=_0.60", lambda s: s["D_close_ok"]),
        ("Confirm_opposing_wick_both_<=_0.40", lambda s: s["D_wick_ok"]),
        ("Reclaim_extension_>=_0.10_ATR", lambda s: s["D_extension_ok"]),
        ("All_confirmation_quality", lambda s: s["D_quality_ok"]),
        ("Stop_ATR_and_confirmation", lambda s: s["stop_atr_ratio"] >= STOP_ATR_MIN and s["D_quality_ok"]),
    ]:
        subset = [(sym, candles, s) for sym, candles, s in all_signals if predicate(s)]
        outcomes = [simulate(candles, s, False) for sym, candles, s in subset]
        ssum = summarize(outcomes, metric_name)
        feature_rows.append(ssum)

    # Chronological splits are reported as diagnostic checks only; the thresholds
    # were motivated by earlier exploration, so neither split is called pristine OOS.
    split_metrics = {}
    for split_name, lower, upper in [
        ("SEP02_OCT31", START, int(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp() * 1000)),
        ("NOV01_DEC07", int(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp() * 1000), FOLLOW_END),
    ]:
        split_metrics[split_name] = {}
        selected = [(sym, candles, s) for sym, candles, s in all_signals if lower <= s["entry_time"] < upper]
        for variant, accept in variant_defs.items():
            protect = variant in ("C_CHECKPOINT_PROTECT", "E_COMBINED_B_C_D")
            subset = [(sym, candles, s) for sym, candles, s in selected if accept(s)]
            outcomes = [simulate(candles, s, protect) for sym, candles, s in subset]
            split_metrics[split_name][variant] = summarize(outcomes, variant)

    metrics_csv = OUT / "variant_metrics.csv"
    metric_fields = list(next(iter(variant_results.values())).keys())
    with metrics_csv.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=metric_fields)
        writer.writeheader()
        for row in variant_results.values():
            writer.writerow({k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in row.items()})
    feature_fields = list(feature_rows[0].keys()) if feature_rows else []
    with (OUT / "feature_ablation.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=feature_fields)
        writer.writeheader()
        for row in feature_rows:
            writer.writerow({k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in row.items()})

    signal_fields = sorted({key for row in signal_output for key in row})
    with (OUT / "signals_with_variants.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=signal_fields)
        writer.writeheader()
        writer.writerows(signal_output)

    (OUT / "per_symbol_metrics.json").write_text(json.dumps(per_symbol, indent=2))
    baseline_n = variant_results["A_BASELINE"]["signals"]
    final_summary = {
        "title": "SPLED Run 511077 controlled SL-reduction ablation",
        "baseline_reproduction": {
            "expected_clean_baseline_signals": 418,
            "observed_clean_baseline_signals": baseline_n,
            "exact_reproduction": baseline_n == 418,
            "frozen_universe_symbols": len(symbols),
            "complete_continuous_history_symbols": len(complete_symbols),
            "complete_history_symbol_list": complete_symbols,
        },
        "variants": variant_results,
        "feature_ablation": feature_rows,
        "chronological_diagnostic_splits": split_metrics,
        "methodology": {
            "source_run": "51107710985",
            "prior_replay_run": "51708480579",
            "market": "Binance USD-M USDT perpetual futures",
            "data": "Binance Vision 1m OHLCV archives",
            "entry_window_utc": ["2026-09-02 00:00", "2026-12-08 00:00 exclusive"],
            "entry_window_days": 97,
            "outcome_horizon": "up to 168 hours from entry, limited by available follow-up bars",
            "entry_proxy": "next 1m candle open after two closed confirmation candles; source actually enters on first aggTrade after the second candle close",
            "same_candle_order": "stop-first whenever active stop and target both lie inside a single 1m candle",
            "universe": "exact frozen 185-pair candidate list from previous replay; only full continuous 98-day candle histories counted",
            "baseline_filters": {
                "ATR14_min_pct": ATR_MIN_PCT,
                "current_5m_quote_volume_vs_previous_11x5m_mean_min": VOLUME_RATIO_MIN,
                "structural_stop_max_pct": MAX_STOP_PCT,
                "target_pct": TARGET_PCT,
                "confirmations": 2,
                "side_cooldown_minutes": 15,
            },
            "B_filter": f"structural stop distance / ATR14 percent >= {STOP_ATR_MIN:.2f}; does not tighten or widen stop",
            "C_protection": {
                "checkpoint": "favourable +0.30% from entry",
                "protected_stop": f"favourable +{PROTECTED_STOP_GROSS_PCT:.2f}% from entry",
                "fee_per_side_pct": FEE_PER_SIDE_PCT,
                "slippage_per_side_pct": SLIPPAGE_PER_SIDE_PCT,
                "round_trip_cost_pct": ROUND_TRIP_COST_PCT,
                "activation": "protected stop becomes active on the next 1m candle after the checkpoint candle; this avoids intrabar lookahead",
            },
            "D_filter": {
                "both_confirmation_candles_directional_body_over_range_min": D_BODY_MIN,
                "both_confirmation_candles_close_location_min": D_CLOSE_LOCATION_MIN,
                "both_confirmation_candles_opposing_wick_over_range_max": D_OPPOSING_WICK_MAX,
                "second_confirmation_reclaim_extension_over_ATR_min": D_RECLAIM_EXTENSION_ATR_MIN,
                "note": "the base strategy already requires both confirmation candles to hold the sweep extreme and close beyond the reclaimed reference; D adds the listed candle-quality thresholds",
            },
            "E_combination": "B + C + D",
            "net_R_model": "net return percentage divided by initial structural stop distance percentage plus 0.19% round-trip fee/slippage assumption; no position queue/collateral admission simulated",
            "portfolio_limits": "max 3 positions, collateral, daily loss, and aggregate open risk gates are not simulated",
            "survivorship_and_sample": "frozen symbol list is reused from the earlier test, not a truly historical point-in-time universe; only symbols with a complete continuous test/follow-up series are included",
            "threshold_status": "exploratory candidate thresholds; chronological split is diagnostic, not pristine untouched validation",
        },
        "archive_status": {
            "requested": len(items),
            "downloaded": len(items) - len(failed),
            "failed_count": len(failed),
        },
    }
    (OUT / "summary.json").write_text(json.dumps(final_summary, indent=2))
    print("FINAL_SUMMARY", json.dumps({
        "baseline_n": baseline_n,
        "baseline_exact_418": baseline_n == 418,
        "variants": {k: {
            "n": v["signals"],
            "sl_pct": v["original_full_sl_pct"],
            "target_pct": v["target_hit_pct"],
            "protected": v["protected_exits"],
            "avg_net_R": v["avg_net_R"],
            "pf": v["profit_factor_net_R"],
        } for k, v in variant_results.items()},
        "archive_downloaded": len(items) - len(failed),
    }), flush=True)
    if baseline_n < 400:
        print("WARNING: baseline candidate sample below 400; no 400+ claim permitted.", flush=True)
    if baseline_n != 418:
        print("WARNING: baseline does not exactly reproduce the prior clean sample; inspect symbol_stats and archive_status.", flush=True)

if __name__ == "__main__":
    main()
