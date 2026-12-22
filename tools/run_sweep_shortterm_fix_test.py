#!/usr/bin/env python3
"""Short-term independent sweep/reclaim experiment.

Keeps ATR% >= 0.80 and 5m volume ratio >= 1.50 as hard gates.
Replays multiple entry confirmations and structural stop definitions over the
same historical 1m Binance USD-M archive window. No production/#70 files are
modified. Same-minute stop/target collision is conservatively stop-first.
"""
import argparse, bisect, concurrent.futures, csv, json, os
from datetime import datetime, timezone
from collections import defaultdict

import run70_liquidity_intelligence as archive
import run_liquidity_sweep_scale_test as detector

HORIZON = 120
FEE_ROUND_TRIP_PCT = 0.15
SPLIT_CUT_UTC = "2026-11-26T07:09:11.999000+00:00"
TARGETS = [0.30, 0.50, 0.60, 0.70]
FILTERS = {
    "ATR_VOL_HARD_ONLY": lambda f: True,
    "ATR_VOL_PLUS_15M_FLOW": lambda f: f["flow15_aligned"] is not None and f["flow15_aligned"] >= 0,
    "ATR_VOL_PLUS_BOTH_FLOWS": lambda f: f["flow5_aligned"] is not None and f["flow5_aligned"] >= 0 and f["flow15_aligned"] is not None and f["flow15_aligned"] >= 0,
    "ATR_VOL_PLUS_POC": lambda f: f["poc_aligned"],
    "ATR_VOL_PLUS_15M_FLOW_POC": lambda f: f["flow15_aligned"] is not None and f["flow15_aligned"] >= 0 and f["poc_aligned"],
    "ATR_VOL_PLUS_BOTH_FLOWS_POC": lambda f: f["flow5_aligned"] is not None and f["flow5_aligned"] >= 0 and f["flow15_aligned"] is not None and f["flow15_aligned"] >= 0 and f["poc_aligned"],
    "ATR_VOL_PLUS_15M_FLOW_VWAP": lambda f: f["flow15_aligned"] is not None and f["flow15_aligned"] >= 0 and f["vwap_aligned"],
    "ATR_VOL_PLUS_VOLUME_3_TO_6": lambda f: 3.0 <= f["volume_ratio_5m"] < 6.0,
    "ATR_VOL_PLUS_SWEEP_DEPTH_1_5_TO_3_ATR": lambda f: 1.5 <= f["sweep_depth_atr"] <= 3.0,
    "ATR_VOL_PLUS_15M_FLOW_AND_DEPTH": lambda f: f["flow15_aligned"] is not None and f["flow15_aligned"] >= 0 and 1.5 <= f["sweep_depth_atr"] <= 3.0,
    "ATR_VOL_PLUS_15M_FLOW_AND_VOLUME_3_TO_6": lambda f: f["flow15_aligned"] is not None and f["flow15_aligned"] >= 0 and 3.0 <= f["volume_ratio_5m"] < 6.0,
    "ATR_VOL_PLUS_FLOW5_0_20": lambda f: f["flow5_aligned"] is not None and f["flow5_aligned"] >= 0.20,
    "ATR_VOL_PLUS_FLOW15_0_10": lambda f: f["flow15_aligned"] is not None and f["flow15_aligned"] >= 0.10,
}
ENTRY_MODES = ["IMMEDIATE", "CONFIRM_1_CLOSE", "CONFIRM_2_CLOSES", "RETEST_WITHIN_5M"]
STOP_MODES = ["SWEEP_EXTREME", "RECLAIM_LEVEL", "MICRO_SWING_3M"]


def beyond_reference(close, side, ref):
    return close > ref if side == "LONG" else close < ref


def violates_sweep(rows, j, side, sweep_extreme):
    return rows[j][3] < sweep_extreme if side == "LONG" else rows[j][2] > sweep_extreme


def choose_entry(rows, i, side, ref, sweep_extreme, atr, mode):
    if mode == "IMMEDIATE":
        return i + 1 if i + 1 < len(rows) else None
    if mode == "CONFIRM_1_CLOSE":
        j = i + 1
        if j + 1 < len(rows) and not violates_sweep(rows, j, side, sweep_extreme) and beyond_reference(rows[j][4], side, ref):
            return j + 1
        return None
    if mode == "CONFIRM_2_CLOSES":
        checks = [i + 1, i + 2]
        if checks[-1] + 1 >= len(rows):
            return None
        for j in checks:
            if violates_sweep(rows, j, side, sweep_extreme) or not beyond_reference(rows[j][4], side, ref):
                return None
        return checks[-1] + 1
    if mode == "RETEST_WITHIN_5M":
        if not atr or atr <= 0:
            return None
        for j in range(i + 1, min(i + 6, len(rows) - 1)):
            if violates_sweep(rows, j, side, sweep_extreme):
                return None
            if not beyond_reference(rows[j][4], side, ref):
                return None
            touched = (rows[j][3] <= ref + 0.15 * atr) if side == "LONG" else (rows[j][2] >= ref - 0.15 * atr)
            if touched:
                return j + 1
        return None
    return None


def choose_stop(rows, i, entry_i, side, ref, sweep_extreme, atr, mode):
    if not atr or atr <= 0:
        return None
    if mode == "SWEEP_EXTREME":
        return sweep_extreme - 0.20 * atr if side == "LONG" else sweep_extreme + 0.20 * atr
    if mode == "RECLAIM_LEVEL":
        return ref - 0.20 * atr if side == "LONG" else ref + 0.20 * atr
    if mode == "MICRO_SWING_3M":
        lo_i = max(i, entry_i - 3)
        prior = rows[lo_i:entry_i]
        if not prior:
            return None
        if side == "LONG":
            return min(r[3] for r in prior) - 0.10 * atr
        return max(r[2] for r in prior) + 0.10 * atr
    return None


def simulate(rows, entry_i, side, entry, stop):
    sign = 1.0 if side == "LONG" else -1.0
    risk_pct = abs(entry - stop) / entry * 100.0
    stop_min = None
    target_min = {f"{x:.2f}": None for x in TARGETS}
    end_i = min(len(rows) - 1, entry_i + HORIZON)
    for j in range(entry_i, end_i + 1):
        r = rows[j]
        stop_now = r[3] <= stop if side == "LONG" else r[2] >= stop
        # Conservative ordering: if a 1m candle touches both SL and target,
        # count the stop first and do not credit any target in that candle.
        if stop_now:
            stop_min = j - entry_i
            break
        for tp in TARGETS:
            key = f"{tp:.2f}"
            if target_min[key] is not None:
                continue
            level = entry * (1.0 + sign * tp / 100.0)
            hit = r[2] >= level if side == "LONG" else r[3] <= level
            if hit:
                target_min[key] = j - entry_i
    mark_returns = {}
    for horizon in (60, 120):
        j = min(entry_i + horizon, len(rows) - 1)
        mark_returns[str(horizon)] = (rows[j][4] - entry) / entry * 100.0 * sign
    return {
        "risk_pct": risk_pct,
        "stop_min": stop_min,
        "target_min": target_min,
        "mark_return_60": mark_returns["60"],
        "mark_return_120": mark_returns["120"],
    }


def trade_return(sim, tp, horizon):
    key = f"{tp:.2f}"
    tm = sim["target_min"][key]
    sm = sim["stop_min"]
    if tm is not None and tm <= horizon and (sm is None or tm < sm):
        gross = tp
        result = "TARGET"
        held = tm
    elif sm is not None and sm <= horizon:
        gross = -sim["risk_pct"]
        result = "STOP"
        held = sm
    else:
        gross = sim[f"mark_return_{horizon}"]
        result = "TIME_EXIT"
        held = horizon
    return gross - FEE_ROUND_TRIP_PCT, result, held


def summarize(records, target, horizon):
    n = len(records)
    if not n:
        return {"n": 0}
    returns = []
    states = defaultdict(int)
    target_times = []
    stop_times = []
    risks = []
    for r in records:
        ret, state, held = trade_return(r["sim"], target, horizon)
        returns.append(ret)
        states[state] += 1
        risks.append(r["sim"]["risk_pct"])
        if state == "TARGET":
            target_times.append(held)
        elif state == "STOP":
            stop_times.append(held)
    return {
        "n": n,
        "target_n": states["TARGET"],
        "target_hit_pct": round(states["TARGET"] / n * 100.0, 2),
        "sl_n": states["STOP"],
        "sl_pct": round(states["STOP"] / n * 100.0, 2),
        "time_exit_n": states["TIME_EXIT"],
        "net_mean_pct": round(sum(returns) / n, 4),
        "net_median_pct": round(sorted(returns)[n // 2], 4),
        "median_risk_pct": round(sorted(risks)[n // 2], 4),
        "p75_risk_pct": round(sorted(risks)[int((n - 1) * 0.75)], 4),
        "median_target_minutes": round(sorted(target_times)[len(target_times) // 2], 2) if target_times else None,
        "median_stop_minutes": round(sorted(stop_times)[len(stop_times) // 2], 2) if stop_times else None,
    }


def make_events(symbol, rows, start_ms, decision_end_ms):
    if len(rows) < 500:
        return []
    times = [r[6] for r in rows]
    lows = [r[3] for r in rows]
    highs = [r[2] for r in rows]
    prior_low = detector.rolling_extreme(lows, 60, True)
    prior_high = detector.rolling_extreme(highs, 60, False)
    recent_low = detector.rolling_extreme(lows, 15, True)
    recent_high = detector.rolling_extreme(highs, 15, False)
    start_i = max(240, bisect.bisect_left(times, start_ms))
    end_i = min(len(rows) - HORIZON - 2, bisect.bisect_right(times, decision_end_ms))
    last_signal = {"LONG": -10**9, "SHORT": -10**9}
    events = []
    for i in range(start_i, end_i):
        ref_i = i - 15
        if prior_low[ref_i] is None or prior_high[ref_i] is None:
            continue
        lo_level, hi_level = prior_low[ref_i], prior_high[ref_i]
        close_now, close_prev = rows[i][4], rows[i - 1][4]
        long_signal = recent_low[i] < lo_level and close_now > lo_level and close_prev <= lo_level
        short_signal = recent_high[i] > hi_level and close_now < hi_level and close_prev >= hi_level
        if long_signal and short_signal:
            continue
        side = "LONG" if long_signal else ("SHORT" if short_signal else None)
        if side is None or i - last_signal[side] < 15:
            continue
        entry0 = rows[i + 1][1]
        if entry0 <= 0:
            continue
        sweep_extreme = recent_low[i] if side == "LONG" else recent_high[i]
        ref = lo_level if side == "LONG" else hi_level
        feats = detector.market_features(rows, i, side, recent_low[i], recent_high[i], entry0)
        atr = feats.get("atr14")
        atr_pct = (atr / entry0 * 100.0) if atr else 0.0
        volume_ratio = feats.get("volume_ratio_5m")
        # User's two mandatory gates remain unchanged throughout all tests.
        if atr_pct < 0.80 or volume_ratio is None or volume_ratio < 1.50:
            last_signal[side] = i
            continue
        sweep_depth_atr = abs(ref - sweep_extreme) / atr if atr else 0.0
        feature = {
            "flow5_aligned": feats.get("flow5_aligned"),
            "flow15_aligned": feats.get("flow15_aligned"),
            "vwap_aligned": bool(feats.get("vwap_aligned")),
            "poc_aligned": bool(feats.get("poc_aligned")),
            "trend_aligned": bool(feats.get("trend_aligned")),
            "rsi_aligned": bool(feats.get("rsi_aligned")),
            "volume_ratio_5m": volume_ratio,
            "sweep_depth_atr": sweep_depth_atr,
        }
        for filter_name, filter_fn in FILTERS.items():
            if not filter_fn(feature):
                continue
            for entry_mode in ENTRY_MODES:
                entry_i = choose_entry(rows, i, side, ref, sweep_extreme, atr, entry_mode)
                if entry_i is None or entry_i >= len(rows):
                    continue
                entry = rows[entry_i][1]
                if entry <= 0:
                    continue
                for stop_mode in STOP_MODES:
                    stop = choose_stop(rows, i, entry_i, side, ref, sweep_extreme, atr, stop_mode)
                    if stop is None or (side == "LONG" and stop >= entry) or (side == "SHORT" and stop <= entry):
                        continue
                    sim = simulate(rows, entry_i, side, entry, stop)
                    events.append({
                        "time_utc": datetime.fromtimestamp(rows[i][6] / 1000, timezone.utc).isoformat(),
                        "symbol": symbol,
                        "side": side,
                        "filter": filter_name,
                        "entry_mode": entry_mode,
                        "stop_mode": stop_mode,
                        "entry": entry,
                        "stop": stop,
                        "entry_delay_min": entry_i - (i + 1),
                        "atr_pct": atr_pct,
                        "volume_ratio_5m": volume_ratio,
                        "sweep_depth_atr": sweep_depth_atr,
                        "risk_pct": sim["risk_pct"],
                        "flow5_aligned": feature["flow5_aligned"],
                        "flow15_aligned": feature["flow15_aligned"],
                        "vwap_aligned": feature["vwap_aligned"],
                        "poc_aligned": feature["poc_aligned"],
                        "trend_aligned": feature["trend_aligned"],
                        "rsi_aligned": feature["rsi_aligned"],
                        "sim": sim,
                    })
        last_signal[side] = i
    return events


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start-utc", required=True)
    ap.add_argument("--end-utc", required=True)
    ap.add_argument("--symbols", type=int, default=60)
    ap.add_argument("--output", default="shortterm_sweep_report")
    args = ap.parse_args()
    os.makedirs(args.output, exist_ok=True)
    start_dt = datetime.fromisoformat(args.start_utc.replace("Z", "+00:00")).astimezone(timezone.utc)
    end_dt = datetime.fromisoformat(args.end_utc.replace("Z", "+00:00")).astimezone(timezone.utc)
    start_ms = int(start_dt.timestamp() * 1000)
    end_ms = int(end_dt.timestamp() * 1000)
    decision_end_ms = end_ms - HORIZON * 60_000
    chosen = detector.SYMBOLS[:args.symbols]
    all_events = []
    symbol_results = []

    def load(sym):
        rows = archive.fetch_1m_history(sym, start_ms - 5 * 60 * 60_000, end_ms)
        return sym, rows

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        futures = {pool.submit(load, s): s for s in chosen}
        for future in concurrent.futures.as_completed(futures):
            sym = futures[future]
            try:
                sym, rows = future.result()
                ev = make_events(sym, rows, start_ms, decision_end_ms)
                all_events.extend(ev)
                symbol_results.append({"symbol": sym, "bars": len(rows), "scenario_rows": len(ev), "status": "ok"})
                print(f"{sym}: {len(rows)} bars; {len(ev)} scenario rows", flush=True)
            except Exception as exc:
                symbol_results.append({"symbol": sym, "status": "error", "error": str(exc)})
                print(f"{sym}: ERROR {exc}", flush=True)

    if not all_events:
        raise RuntimeError("No short-term events found")
    all_events.sort(key=lambda x: (x["time_utc"], x["symbol"], x["filter"], x["entry_mode"], x["stop_mode"]))
    cut = datetime.fromisoformat(SPLIT_CUT_UTC).astimezone(timezone.utc)
    for e in all_events:
        e["split"] = "train" if datetime.fromisoformat(e["time_utc"]).astimezone(timezone.utc) < cut else "holdout"

    scenario_map = defaultdict(list)
    for e in all_events:
        scenario_map[(e["filter"], e["entry_mode"], e["stop_mode"], e["split"])].append(e)

    summary_rows = []
    for (filter_name, entry_mode, stop_mode, split), records in sorted(scenario_map.items()):
        for tp in TARGETS:
            for horizon in (60, 120):
                s = summarize(records, tp, horizon)
                summary_rows.append({
                    "filter": filter_name, "entry_mode": entry_mode, "stop_mode": stop_mode,
                    "split": split, "target_pct": tp, "horizon_min": horizon, **s
                })

    # Select only using training data; holdout remains untouched for the readout.
    train_rank = [r for r in summary_rows if r["split"] == "train" and r["target_pct"] == 0.60 and r["horizon_min"] == 60 and r.get("n", 0) >= 25]
    train_rank.sort(key=lambda r: (r.get("net_mean_pct", -999), r.get("target_pct", 0)), reverse=True)
    report = [
        "# SPLED — Short-term Sweep / Stop Fix Experiment", "",
        f"- Exact archive window: {start_dt.isoformat()} to {end_dt.isoformat()}",
        f"- Curated USD-M universe configured: {len(chosen)}",
        f"- Total scenario rows: {len(all_events)}",
        "- Hard gates held constant: 1m ATR(14) / entry >= 0.80%; 5m quote-volume ratio >= 1.50",
        "- Target benchmarks: 0.30%, 0.50%, 0.60%, 0.70%; measured over 60m and 120m",
        "- Round-trip fee assumption: 0.15% (0.075% each side); slippage/funding are not included",
        "- Same-minute SL/TP collisions counted as stop-first",
        "- Split cutoff fixed to the prior diagnostic's chronological 80/20 boundary; no holdout tuning",
        "", "## Training-selected candidates (0.60% target, 60-minute horizon)", "",
        "| Filter | Entry | Stop | Train N | Train TP% | Train SL% | Train net avg | Holdout N | Holdout TP% | Holdout SL% | Holdout net avg |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"
    ]
    hold_lookup = {(r["filter"], r["entry_mode"], r["stop_mode"]): r for r in summary_rows if r["split"] == "holdout" and r["target_pct"] == 0.60 and r["horizon_min"] == 60}
    for r in train_rank[:20]:
        h = hold_lookup.get((r["filter"], r["entry_mode"], r["stop_mode"]), {})
        def fmt(x, k):
            return "n/a" if x.get(k) is None else str(x.get(k))
        report.append(
            f"| {r['filter']} | {r['entry_mode']} | {r['stop_mode']} | {r['n']} | {fmt(r,'target_hit_pct')} | "
            f"{fmt(r,'sl_pct')} | {fmt(r,'net_mean_pct')} | {fmt(h,'n')} | {fmt(h,'target_hit_pct')} | "
            f"{fmt(h,'sl_pct')} | {fmt(h,'net_mean_pct')} |"
        )
    report += ["", "## Full scenario metrics", "",
               "Detailed per-filter, entry, stop, target and horizon results are in scenarios.csv.",
               "Event-level rows including target/stop timing are in event_scenarios.csv.",
               "", "## Interpretation guardrails", "",
               "- ATR and volume hard gates are never relaxed.",
               "- Entry choices are immediate, 1-close acceptance, 2-close acceptance, or a reclaim retest within five minutes.",
               "- Stop choices are swept-extreme structural stop, reclaim-level invalidation stop, or 3-minute local swing stop.",
               "- A stop definition is not accepted just because it creates a high win rate; compare net expectancy and stop-risk distribution.",
               "- This is event-level research, not concurrent-position portfolio P&L. Overlapping signals are not capacity-limited.",
               "- The retest/confirmation logic uses only bars closed before the assumed entry; no future candles are used to set entry or stop.",
               "- Historical archive candles are re-downloaded for the exact dates; this is the same time window and configured universe, not the same previously saved raw candle file (the earlier artifact did not include raw candles).",
               "- No original #70 engine, production branch, or Android APK is modified."]
    with open(os.path.join(args.output, "report.md"), "w") as f:
        f.write("\n".join(report) + "\n")
    with open(os.path.join(args.output, "scenarios.csv"), "w", newline="") as f:
        fields = sorted({k for row in summary_rows for k in row})
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader(); w.writerows(summary_rows)
    with open(os.path.join(args.output, "event_scenarios.csv"), "w", newline="") as f:
        fields = ["time_utc","split","symbol","side","filter","entry_mode","stop_mode","entry","stop","entry_delay_min","atr_pct","volume_ratio_5m","sweep_depth_atr","risk_pct","flow5_aligned","flow15_aligned","vwap_aligned","poc_aligned","trend_aligned","rsi_aligned","stop_min","target_0.30_min","target_0.50_min","target_0.60_min","target_0.70_min"]
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for e in all_events:
            row = {k:e.get(k) for k in fields if k not in ("stop_min","target_0.30_min","target_0.50_min","target_0.60_min","target_0.70_min")}
            row["stop_min"] = e["sim"]["stop_min"]
            for tp in TARGETS:
                row[f"target_{tp:.2f}_min"] = e["sim"]["target_min"][f"{tp:.2f}"]
            w.writerow(row)
    with open(os.path.join(args.output, "summary.json"), "w") as f:
        json.dump({
            "window": {"start": start_dt.isoformat(), "end": end_dt.isoformat(), "split_cut": SPLIT_CUT_UTC},
            "hard_gates": {"atr_pct_min": 0.80, "volume_ratio_5m_min": 1.50},
            "fees": {"round_trip_pct": FEE_ROUND_TRIP_PCT, "per_side_pct": FEE_ROUND_TRIP_PCT/2},
            "symbols": symbol_results,
            "scenario_rows": len(all_events),
            "scenario_summaries": summary_rows,
            "training_ranked_060_60m": train_rank[:20],
        }, f, indent=2)
    print("\n".join(report), flush=True)


if __name__ == "__main__":
    main()
