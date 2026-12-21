#!/usr/bin/env python3
"""Independent large-scale liquidity-sweep/reclaim USD-M Futures replay.

Signals are generated directly from 1m price/volume data. No #70 signal,
score, side, candidate list or entry is used. The older liquidity archive
module is imported only for Binance public archive parsing/download helpers
and optional historical depth/OI/funding snapshots.
"""
import argparse
import bisect
import concurrent.futures
import csv
import json
import math
import os
from collections import defaultdict, deque
from datetime import datetime, timezone, timedelta

import run70_liquidity_intelligence as archive

SYMBOLS = [
    "BTCUSDT","ETHUSDT","BNBUSDT","SOLUSDT","XRPUSDT","DOGEUSDT","ADAUSDT",
    "LINKUSDT","BCHUSDT","LTCUSDT","DOTUSDT","AVAXUSDT","TRXUSDT","UNIUSDT",
    "ETCUSDT","NEARUSDT","FILUSDT","APTUSDT","SUIUSDT","ARBUSDT","OPUSDT",
    "INJUSDT","SEIUSDT","WIFUSDT","PEPEUSDT","TIAUSDT","TONUSDT","ATOMUSDT",
    "ICPUSDT","XLMUSDT","HBARUSDT","FETUSDT","RENDERUSDT","AAVEUSDT","CRVUSDT",
    "LDOUSDT","ONDOUSDT","JUPUSDT","ENAUSDT","PENDLEUSDT","ZKUSDT","STRKUSDT",
    "BLURUSDT","NOTUSDT","PYTHUSDT","JTOUSDT","WLDUSDT","GALAUSDT","SANDUSDT",
    "MANAUSDT","AXSUSDT","DYDXUSDT","RUNEUSDT","ZECUSDT","DASHUSDT","ALGOUSDT",
    "VETUSDT","CHZUSDT","1000SHIBUSDT","1000BONKUSDT","1000PEPEUSDT","APEUSDT",
    "COMPUSDT","SNXUSDT","YFIUSDT","QNTUSDT","EGLDUSDT","KASUSDT","BOMEUSDT",
    "PEOPLEUSDT","ORDIUSDT","MKRUSDT","GMTUSDT","CAKEUSDT","1INCHUSDT","MASKUSDT"
]
MINUTE_MS = 60_000
HORIZON_MIN = 1_440
POST_WINDOWS = [5,10,15,30,60,120,240,480,720,1440]


def rolling_extreme(values, width, want_min=True):
    q = deque()
    out = [None] * len(values)
    for i, value in enumerate(values):
        while q and q[0] <= i - width:
            q.popleft()
        if want_min:
            while q and values[q[-1]] >= value:
                q.pop()
        else:
            while q and values[q[-1]] <= value:
                q.pop()
        q.append(i)
        if i >= width - 1:
            out[i] = values[q[0]]
    return out


def ema(values, period):
    if len(values) < period:
        return None
    k = 2.0 / (period + 1.0)
    result = sum(values[:period]) / period
    for value in values[period:]:
        result = value * k + result * (1.0 - k)
    return result


def rsi(values, period=14):
    if len(values) <= period:
        return None
    gains = losses = 0.0
    for i in range(len(values) - period, len(values)):
        change = values[i] - values[i-1]
        if change > 0:
            gains += change
        else:
            losses -= change
    if losses == 0:
        return 100.0
    if gains == 0:
        return 0.0
    rs = gains / losses
    return 100.0 - 100.0 / (1.0 + rs)


def aligned_flow(rows, side):
    total = sum(r[7] for r in rows)
    buy = sum(r[10] for r in rows)
    raw = (2.0 * buy - total) / total if total > 0 else None
    if raw is None:
        return None
    return raw if side == "LONG" else -raw


def market_features(rows, i, side, sweep_low, sweep_high, entry):
    sign = 1.0 if side == "LONG" else -1.0
    flow5 = aligned_flow(rows[i-4:i+1], side)
    flow15 = aligned_flow(rows[i-14:i+1], side)

    vwap_rows = rows[i-59:i+1]
    base_volume = sum(r[5] for r in vwap_rows)
    vwap = (sum(((r[2]+r[3]+r[4])/3.0)*r[5] for r in vwap_rows) / base_volume
            if base_volume > 0 else None)
    vwap_aligned = vwap is not None and sign * (rows[i][4] - vwap) >= 0

    # Compare the latest five-minute quote volume with the mean of the prior
    # eleven five-minute blocks. All blocks end no later than the signal bar.
    current_qv = sum(r[7] for r in rows[i-4:i+1])
    prior_qv = [sum(r[7] for r in rows[k:k+5]) for k in range(i-59, i-4, 5)]
    prior_mean = sum(prior_qv) / len(prior_qv) if prior_qv else 0.0
    volume_ratio = current_qv / prior_mean if prior_mean > 0 else None

    # Four-hour rolling volume-profile point of control, weighted by quote value.
    profile = defaultdict(float)
    step = entry * 0.001
    for r in rows[i-239:i+1]:
        profile[round(r[4] / step)] += r[7]
    poc = max(profile, key=profile.get) * step if profile else None
    poc_aligned = poc is not None and sign * (rows[i][4] - poc) >= 0

    close_window = [r[4] for r in rows[i-59:i+1]]
    ema20 = ema(close_window[-30:], 20)
    ema50 = ema([r[4] for r in rows[i-99:i+1]], 50)
    trend_aligned = (ema20 is not None and ema50 is not None and
                     sign * (ema20 - ema50) >= 0)
    momentum_rsi = rsi([r[4] for r in rows[i-20:i+1]], 14)
    rsi_aligned = (momentum_rsi is not None and
                   (momentum_rsi >= 50 if side == "LONG" else momentum_rsi <= 50))

    tr = []
    for j in range(i-13, i+1):
        prev_close = rows[j-1][4]
        tr.append(max(rows[j][2]-rows[j][3],
                      abs(rows[j][2]-prev_close),
                      abs(rows[j][3]-prev_close)))
    atr14 = sum(tr) / len(tr) if tr else None
    # Structural stop sits beyond the actual sweep extreme, with a volatility
    # buffer. It is not a fixed percentage or a fixed SL range.
    stop = (sweep_low - 0.20*atr14 if side == "LONG"
            else sweep_high + 0.20*atr14) if atr14 else None

    return {
        "flow5_aligned": flow5,
        "flow15_aligned": flow15,
        "vwap": vwap,
        "vwap_aligned": vwap_aligned,
        "volume_ratio_5m": volume_ratio,
        "volume_expansion": volume_ratio is not None and volume_ratio >= 1.20,
        "poc": poc,
        "poc_aligned": poc_aligned,
        "ema20": ema20,
        "ema50": ema50,
        "trend_aligned": trend_aligned,
        "rsi14": momentum_rsi,
        "rsi_aligned": rsi_aligned,
        "atr14": atr14,
        "sweep_extreme": sweep_low if side == "LONG" else sweep_high,
        "stop": stop,
    }


def replay_outcome(rows, i, side, entry, stop, decision_ts):
    target03 = entry * (1.003 if side == "LONG" else 0.997)
    target07 = entry * (1.007 if side == "LONG" else 0.993)
    stop_idx = target_idx = touch03_min = target07_min = None
    end_idx = min(len(rows)-1, i + HORIZON_MIN + 1)

    for j in range(i+1, end_idx+1):
        r = rows[j]
        stop_now = r[3] <= stop if side == "LONG" else r[2] >= stop
        hit03 = r[2] >= target03 if side == "LONG" else r[3] <= target03
        hit07 = r[2] >= target07 if side == "LONG" else r[3] <= target07

        # Same-minute collisions are always treated as stop-first.
        if stop_now:
            stop_idx = j
            break
        if hit03 and touch03_min is None:
            touch03_min = (r[6] - decision_ts) // MINUTE_MS
        if hit07:
            target_idx = j
            target07_min = (r[6] - decision_ts) // MINUTE_MS
            break

    stop_after_min = ((rows[stop_idx][6] - decision_ts) // MINUTE_MS
                      if stop_idx is not None else None)
    post03_min = post07_min = None
    if stop_idx is not None:
        for j in range(stop_idx+1, end_idx+1):
            r = rows[j]
            elapsed = (r[6] - rows[stop_idx][6]) // MINUTE_MS
            hit03 = r[2] >= target03 if side == "LONG" else r[3] <= target03
            hit07 = r[2] >= target07 if side == "LONG" else r[3] <= target07
            if hit03 and post03_min is None:
                post03_min = elapsed
            if hit07 and post07_min is None:
                post07_min = elapsed
            if post03_min is not None and post07_min is not None:
                break

    return {
        "touch03_before_sl_60m": touch03_min is not None and touch03_min <= 60,
        "touch03_before_sl_24h": touch03_min is not None,
        "target07_before_sl_60m": target07_min is not None and target07_min <= 60,
        "target07_before_sl_24h": target_idx is not None,
        "sl_first_60m": stop_after_min is not None and stop_after_min <= 60,
        "sl_first_24h": stop_idx is not None,
        "unresolved_24h": stop_idx is None and target_idx is None,
        "minutes_to_03": touch03_min,
        "minutes_to_target": target07_min,
        "minutes_to_sl": stop_after_min,
        "post_sl_03_min": post03_min,
        "post_sl_target_min": post07_min,
    }


def build_events_for_symbol(symbol, rows, test_start, decision_end):
    if len(rows) < 400:
        return [], {"symbol": symbol, "bars": len(rows), "status": "insufficient_history"}

    times = [r[6] for r in rows]
    lows = [r[3] for r in rows]
    highs = [r[2] for r in rows]
    prior_low = rolling_extreme(lows, 60, True)
    prior_high = rolling_extreme(highs, 60, False)
    recent_low = rolling_extreme(lows, 15, True)
    recent_high = rolling_extreme(highs, 15, False)
    start_i = max(240, bisect.bisect_left(times, test_start))
    end_i = min(len(rows)-HORIZON_MIN-2, bisect.bisect_right(times, decision_end))
    events = []
    last_signal = {"LONG": -10**9, "SHORT": -10**9}
    ambiguous = 0

    for i in range(start_i, end_i):
        # The reference range is the 60 minutes ending 15 minutes before now;
        # the most recent 15 minutes are the sweep/reclaim observation window.
        ref_i = i - 15
        if ref_i < 59 or prior_low[ref_i] is None or prior_high[ref_i] is None:
            continue
        lo_level, hi_level = prior_low[ref_i], prior_high[ref_i]
        close_now, close_prev = rows[i][4], rows[i-1][4]
        long_signal = (recent_low[i] < lo_level and close_now > lo_level and
                       close_prev <= lo_level)
        short_signal = (recent_high[i] > hi_level and close_now < hi_level and
                        close_prev >= hi_level)
        if long_signal and short_signal:
            ambiguous += 1
            continue

        side = "LONG" if long_signal else ("SHORT" if short_signal else None)
        if side is None or i - last_signal[side] < 15:
            continue

        # Next 1m candle open is the first assumed executable entry after the
        # detector has observed a closed signal candle.
        entry = rows[i+1][1]
        if entry <= 0:
            continue
        sl = recent_low[i] if side == "LONG" else recent_high[i]
        feats = market_features(rows, i, side, recent_low[i], recent_high[i], entry)
        stop = feats["stop"]
        if stop is None or (side == "LONG" and stop >= entry) or (side == "SHORT" and stop <= entry):
            continue
        outcome = replay_outcome(rows, i, side, entry, stop, rows[i][6])
        risk_pct = abs(entry-stop)/entry*100.0
        evt = {
            "time_utc": datetime.fromtimestamp(rows[i][6]/1000, timezone.utc).isoformat(),
            "entry_time_utc": datetime.fromtimestamp(rows[i+1][0]/1000, timezone.utc).isoformat(),
            "symbol": symbol,
            "side": side,
            "entry": entry,
            "stop": stop,
            "risk_pct": risk_pct,
            "reference_level": lo_level if side == "LONG" else hi_level,
            "sweep_extreme": sl,
            **feats,
            **outcome,
            "meta_sampled": False,
        }
        events.append(evt)
        last_signal[side] = i

    return events, {"symbol": symbol, "bars": len(rows),
                    "signals": len(events), "ambiguous_sweeps": ambiguous,
                    "status": "ok"}


def add_metadata(events, symbols, start_date, end_date, metadata_symbol_limit):
    meta_symbols = set(symbols[:metadata_symbol_limit])
    eligible = [e for e in events if e["symbol"] in meta_symbols]
    symbol_days = sorted({
        (e["symbol"], datetime.fromisoformat(e["time_utc"]).date())
        for e in eligible
    })
    meta_cache = {}

    def fetch_day(key):
        sym, day = key
        try:
            book = archive.fetch_bookdepth_day(sym, day)
        except Exception as exc:
            book = {}
        try:
            metrics = archive.fetch_metrics_day(sym, day)
        except Exception as exc:
            metrics = []
        return key, book, metrics

    print(f"Loading depth/OI snapshots for {len(symbol_days)} symbol-days "
          f"across {len(meta_symbols)} selected symbols", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
        futures = [pool.submit(fetch_day, key) for key in symbol_days]
        for n, fut in enumerate(concurrent.futures.as_completed(futures), 1):
            key, book, metrics = fut.result()
            meta_cache[key] = (book, metrics)
            if n % 200 == 0:
                print(f"Metadata archives {n}/{len(futures)}", flush=True)

    months = list(archive.month_iter(start_date, end_date))
    funding = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        futures = {pool.submit(archive.fetch_funding, s, months): s for s in meta_symbols}
        for fut in concurrent.futures.as_completed(futures):
            sym = futures[fut]
            try:
                funding[sym] = fut.result()
            except Exception:
                funding[sym] = []

    for e in eligible:
        key = (e["symbol"], datetime.fromisoformat(e["time_utc"]).date())
        book, metrics = meta_cache.get(key, ({}, []))
        ts = int(datetime.fromisoformat(e["time_utc"]).timestamp()*1000)
        booka, band, book_ok = archive.book_at(book, ts, e["side"])
        metric = archive.latest_metric(metrics, ts)
        fund = archive.latest_funding(funding.get(e["symbol"], []), ts)
        flow15 = e["flow15_aligned"]
        oi = metric.get("oi_change_15m_pct") if metric else None
        top = metric.get("top_ls_ratio") if metric else None
        depth_pass = bool(book_ok and booka is not None and booka >= 0.05)
        oi_pass = bool(oi is not None and oi >= 0.05 and flow15 is not None and flow15 > 0)
        position_pass = bool(top is not None and
                             (top < 2.5 if e["side"] == "LONG" else top > 0.4))
        funding_ok = bool(fund is not None and not
                          ((e["side"] == "LONG" and fund > 0.0015) or
                           (e["side"] == "SHORT" and fund < -0.0015)))
        e.update({
            "meta_sampled": True,
            "book_valid": bool(book_ok),
            "book_band_pct": band,
            "depth_imbalance_aligned": booka,
            "depth_pass": depth_pass,
            "oi_change_15m_pct": oi,
            "oi_pass": oi_pass,
            "top_trader_ls_ratio": top,
            "positioning_pass": position_pass,
            "funding_rate": fund,
            "funding_pass": funding_ok,
        })
    return {
        "metadata_symbol_scope": sorted(meta_symbols),
        "metadata_events": len(eligible),
        "metadata_events_with_book": sum(bool(e.get("book_valid")) for e in eligible),
        "metadata_events_with_oi": sum(e.get("oi_change_15m_pct") is not None for e in eligible),
        "metadata_events_with_funding": sum(e.get("funding_rate") is not None for e in eligible),
    }


def is_core(e):
    return (e["flow5_aligned"] is not None and e["flow5_aligned"] >= 0 and
            e["flow15_aligned"] is not None and e["flow15_aligned"] >= 0 and
            e["vwap_aligned"] and e["volume_expansion"])


def cohort_map(e):
    core = is_core(e)
    full_kline = core and e["poc_aligned"] and e["trend_aligned"] and e["rsi_aligned"]
    meta_present = (e.get("book_valid", False) and
                    e.get("oi_change_15m_pct") is not None and
                    e.get("top_trader_ls_ratio") is not None and
                    e.get("funding_rate") is not None)
    return {
        "A Sweep + reclaim": True,
        "B + aligned 5m taker flow": e["flow5_aligned"] is not None and e["flow5_aligned"] >= 0,
        "C + aligned 5m and 15m flow": (
            e["flow5_aligned"] is not None and e["flow5_aligned"] >= 0 and
            e["flow15_aligned"] is not None and e["flow15_aligned"] >= 0),
        "D + flow and VWAP": (
            e["flow5_aligned"] is not None and e["flow5_aligned"] >= 0 and
            e["flow15_aligned"] is not None and e["flow15_aligned"] >= 0 and
            e["vwap_aligned"]),
        "E Core flow + VWAP + volume": core,
        "F Full candle confluence": full_kline,
        "G Core + depth": core and e.get("depth_pass", False),
        "H Core + OI": core and e.get("oi_pass", False),
        "I Core + positioning + funding": (
            core and e.get("positioning_pass", False) and
            e.get("funding_pass", False)),
        "J All available microstructure": (
            full_kline and meta_present and e.get("depth_pass", False) and
            e.get("oi_pass", False) and e.get("positioning_pass", False) and
            e.get("funding_pass", False)),
    }


def pct(n, d):
    return round(100.0*n/d, 2) if d else None


def summarize(events, label):
    n = len(events)
    stop = [e for e in events if e["sl_first_24h"]]
    result = {
        "cohort": label,
        "signals": n,
        "plus_0_30_before_sl_60m": sum(e["touch03_before_sl_60m"] for e in events),
        "plus_0_30_before_sl_60m_pct": pct(sum(e["touch03_before_sl_60m"] for e in events), n),
        "plus_0_30_before_sl_24h": sum(e["touch03_before_sl_24h"] for e in events),
        "plus_0_30_before_sl_24h_pct": pct(sum(e["touch03_before_sl_24h"] for e in events), n),
        "target_0_70_before_sl_60m": sum(e["target07_before_sl_60m"] for e in events),
        "target_0_70_before_sl_60m_pct": pct(sum(e["target07_before_sl_60m"] for e in events), n),
        "target_0_70_before_sl_24h": sum(e["target07_before_sl_24h"] for e in events),
        "target_0_70_before_sl_24h_pct": pct(sum(e["target07_before_sl_24h"] for e in events), n),
        "sl_first_24h": len(stop),
        "sl_first_24h_pct": pct(len(stop), n),
        "sl_first_60m": sum(e["sl_first_60m"] for e in events),
        "sl_first_60m_pct": pct(sum(e["sl_first_60m"] for e in events), n),
        "unresolved_24h": sum(e["unresolved_24h"] for e in events),
        "unresolved_24h_pct": pct(sum(e["unresolved_24h"] for e in events), n),
        "mean_stop_distance_pct": round(sum(e["risk_pct"] for e in events)/n, 4) if n else None,
        "median_stop_distance_pct": round(sorted(e["risk_pct"] for e in events)[n//2], 4) if n else None,
    }
    for w in POST_WINDOWS:
        c03 = sum(e["post_sl_03_min"] is not None and e["post_sl_03_min"] <= w for e in stop)
        c07 = sum(e["post_sl_target_min"] is not None and e["post_sl_target_min"] <= w for e in stop)
        result[f"post_sl_03_{w}m"] = c03
        result[f"post_sl_03_{w}m_pct_of_sl"] = pct(c03, len(stop))
        result[f"post_sl_07_{w}m"] = c07
        result[f"post_sl_07_{w}m_pct_of_sl"] = pct(c07, len(stop))
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=120)
    ap.add_argument("--symbols", type=int, default=60)
    ap.add_argument("--metadata-symbol-limit", type=int, default=25)
    ap.add_argument("--output", default="liquidity_sweep_report")
    args = ap.parse_args()
    os.makedirs(args.output, exist_ok=True)

    utc_today = datetime.now(timezone.utc).date()
    data_end = int(datetime.combine(utc_today-timedelta(days=1),
                                   datetime.max.time(), timezone.utc).timestamp()*1000)
    data_end = (data_end // MINUTE_MS) * MINUTE_MS + MINUTE_MS - 1
    test_start = data_end - args.days*24*60*60*1000
    decision_end = data_end - HORIZON_MIN*MINUTE_MS
    chosen = SYMBOLS[:args.symbols]
    all_events = []
    symbol_stats = []
    print(f"Independent sweep detector: {len(chosen)} curated USDT-M symbols; "
          f"{args.days} days; 1m decision bars; 24h outcome horizon", flush=True)

    def load_and_process(sym):
        rows = archive.fetch_1m_history(sym, test_start-5*60*MINUTE_MS, data_end)
        return sym, rows

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        futures = {pool.submit(load_and_process, s): s for s in chosen}
        for fut in concurrent.futures.as_completed(futures):
            sym = futures[fut]
            try:
                sym, rows = fut.result()
                ev, stats = build_events_for_symbol(sym, rows, test_start, decision_end)
                all_events.extend(ev)
                symbol_stats.append(stats)
                print(f"{sym}: {len(rows)} 1m bars; {len(ev)} sweep signals", flush=True)
            except Exception as exc:
                symbol_stats.append({"symbol": sym, "status": "download_or_replay_error",
                                     "error": str(exc)})
                print(f"{sym}: ERROR {exc}", flush=True)

    all_events.sort(key=lambda e: (e["time_utc"], e["symbol"], e["side"]))
    if not all_events:
        raise RuntimeError("No independent sweep/reclaim events were generated")

    metadata_summary = add_metadata(
        all_events, chosen,
        datetime.fromtimestamp(test_start/1000, timezone.utc).date(),
        datetime.fromtimestamp(data_end/1000, timezone.utc).date(),
        max(0, min(args.metadata_symbol_limit, len(chosen)))
    )

    names = list(cohort_map(all_events[0]).keys())
    cohort_results = []
    cohort_members = {}
    for name in names:
        members = [e for e in all_events if cohort_map(e)[name]]
        cohort_members[name] = members
        cohort_results.append(summarize(members, name))

    # Chronological thirds show whether a rule survives across different regimes.
    period_results = {}
    span = (decision_end - test_start) / 3.0
    for p in range(3):
        lo = test_start + int(p*span)
        hi = test_start + int((p+1)*span)
        subset = [e for e in all_events
                  if lo <= int(datetime.fromisoformat(e["time_utc"]).timestamp()*1000) < hi]
        period_results[f"period_{p+1}"] = {
            "start_utc": datetime.fromtimestamp(lo/1000, timezone.utc).isoformat(),
            "end_utc": datetime.fromtimestamp(hi/1000, timezone.utc).isoformat(),
            "cohorts": [summarize([e for e in subset if cohort_map(e)[name]], name)
                        for name in names]
        }

    start_iso = datetime.fromtimestamp(test_start/1000, timezone.utc).isoformat()
    end_iso = datetime.fromtimestamp(data_end/1000, timezone.utc).isoformat()
    summary = {
        "test_start_utc": start_iso,
        "data_end_utc": end_iso,
        "decision_end_utc": datetime.fromtimestamp(decision_end/1000, timezone.utc).isoformat(),
        "configured_symbols": chosen,
        "symbols_with_data": [s["symbol"] for s in symbol_stats if s.get("status") == "ok"],
        "symbol_stats": symbol_stats,
        "total_sweep_reclaim_signals": len(all_events),
        "metadata": metadata_summary,
        "cohorts": cohort_results,
        "chronological_thirds": period_results,
        "method": {
            "detector": "1m sweep of prior 60m high/low (excluding recent 15m), then close reclaim across level",
            "entry": "next 1m candle open after detector candle closes",
            "stop": "swept 15m-window extreme plus 0.20 x 1m ATR(14) volatility buffer",
            "benchmarks": "+0.30% favourable excursion and +0.70% target from actual next-open entry",
            "horizon": "24 hours, with separate 60-minute metrics",
            "universe": "curated list of up to 60 USD-M USDT perpetual symbols; not a reconstructed historical exchange-wide universe",
            "metadata_scope": f"first {min(args.metadata_symbol_limit, len(chosen))} configured symbols only; depth/OI/funding cohorts use this subset",
            "no_lookahead": "indicator inputs are at/before signal close; entry is next 1m open; outcomes begin after entry",
        }
    }
    with open(os.path.join(args.output, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    with open(os.path.join(args.output, "symbol_stats.json"), "w") as f:
        json.dump(symbol_stats, f, indent=2)
    with open(os.path.join(args.output, "events.csv"), "w", newline="") as f:
        fields = sorted({k for e in all_events for k in e})
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(all_events)

    report = [
        "# SPLED — Independent Liquidity Sweep / Reclaim Large-Scale Replay", "",
        f"- Test window: {start_iso} to {end_iso} UTC",
        f"- Configured universe: {len(chosen)} curated USD-M USDT perpetual symbols",
        f"- Symbols with usable bars: {len(summary['symbols_with_data'])}",
        f"- Decision data: Binance public 1-minute Futures klines",
        f"- Independent sweep/reclaim events: **{len(all_events)}**",
        "- Signal source: this detector only; no #70 scoring or candidate signals are used",
        "- Entry: next 1m candle open; stop: actual sweep extreme plus 0.20 × ATR(14) buffer",
        "- Outcome horizon: 24 hours; 60-minute metrics are separately reported",
        f"- Depth/OI/funding coverage: first {metadata_summary['metadata_symbol_scope'].__len__()} configured symbols; "
        f"{metadata_summary['metadata_events']} events sampled",
        "",
        "## Cohort comparison", "",
        "| Cohort | Signals | +0.30% before SL (60m) | +0.30% before SL (24h) | +0.70% before SL (60m) | +0.70% before SL (24h) | SL first (24h) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in cohort_results:
        def value(k):
            return "n/a" if r[k] is None else f"{r[k]}%"
        report.append(
            f"| {r['cohort']} | {r['signals']} | "
            f"{r['plus_0_30_before_sl_60m']} ({value('plus_0_30_before_sl_60m_pct')}) | "
            f"{r['plus_0_30_before_sl_24h']} ({value('plus_0_30_before_sl_24h_pct')}) | "
            f"{r['target_0_70_before_sl_60m']} ({value('target_0_70_before_sl_60m_pct')}) | "
            f"{r['target_0_70_before_sl_24h']} ({value('target_0_70_before_sl_24h_pct')}) | "
            f"{r['sl_first_24h']} ({value('sl_first_24h_pct')}) |"
        )
    report += ["", "## Post-stop retests", "",
               "Percentages below use SL-first events in that cohort as denominator.",
               "| Cohort | +0.30% within 30m | +0.30% within 60m | +0.30% within 4h | +0.70% within 60m | +0.70% within 4h |",
               "|---|---:|---:|---:|---:|---:|"]
    for r in cohort_results:
        report.append(
            f"| {r['cohort']} | {r['post_sl_03_30m']} ({r['post_sl_03_30m_pct_of_sl']}%) | "
            f"{r['post_sl_03_60m']} ({r['post_sl_03_60m_pct_of_sl']}%) | "
            f"{r['post_sl_03_240m']} ({r['post_sl_03_240m_pct_of_sl']}%) | "
            f"{r['post_sl_07_60m']} ({r['post_sl_07_60m_pct_of_sl']}%) | "
            f"{r['post_sl_07_240m']} ({r['post_sl_07_240m_pct_of_sl']}%) |"
        )
    report += ["", "## Chronological stability", ""]
    for key, period in period_results.items():
        report.append(f"### {key}: {period['start_utc']} to {period['end_utc']}")
        report.append("| Cohort | Signals | +0.30% (24h) | +0.70% (24h) | SL first (24h) |")
        report.append("|---|---:|---:|---:|---:|")
        for r in period["cohorts"]:
            report.append(
                f"| {r['cohort']} | {r['signals']} | {r['plus_0_30_before_sl_24h_pct']}% | "
                f"{r['target_0_70_before_sl_24h_pct']}% | {r['sl_first_24h_pct']}% |"
            )
        report.append("")
    report += [
        "## Important limits", "",
        "- This is a historical event replay, not portfolio P&L. Repeated events may overlap and no simultaneous-position cap is applied.",
        "- The 0.30% and 0.70% levels are measurement benchmarks, not a claim that the system has learned an optimal dynamic target.",
        "- Stop placement is structural in this experiment, but the 0.20 × ATR buffer is a test parameter, not a validated universal optimum.",
        "- Same-minute stop/favourable collisions count as stop-first. OHLC data cannot reveal the tick-by-tick path inside a 1m candle.",
        "- Fees, slippage, funding payments, queue position, partial fills and liquidation execution are not included in event outcomes.",
        "- Depth/OI/top-trader/funding features are only tested on the configured metadata subset and only where public archive snapshots exist.",
        "- The curated universe is not a reconstructed historical 500-pair universe; delisted/expired contracts and historical membership may be missing.",
        "- Results are for research only. No Android APK, live execution path, or original strategy source is modified by this test."
    ]
    with open(os.path.join(args.output, "report.md"), "w") as f:
        f.write("\n".join(report) + "\n")
    print("\n".join(report), flush=True)


if __name__ == "__main__":
    main()
