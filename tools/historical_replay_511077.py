#!/usr/bin/env python3
"""
Replays the exact EnhancedSweepStrategy logic from run 51107710985 against
Binance USD-M 1m kline archives. 1m OHLCV cannot recover the true aggTrade
entry print or intrabar ordering, so entry is approximated at the next 1m
open after the second confirmation. Any same-bar SL + favourable touch is
classified conservatively as SL-first.
"""
import csv, io, json, math, os, time, zipfile, requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from collections import defaultdict

BASE = Path("replay-data")
CACHE = BASE / "cache"
REPORTS = Path("reports")
BASE.mkdir(exist_ok=True); CACHE.mkdir(parents=True, exist_ok=True); REPORTS.mkdir(exist_ok=True)

START = int(datetime(2025, 12, 1, tzinfo=timezone.utc).timestamp() * 1000)
END = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp() * 1000)
FOLLOW_END = int(datetime(2026, 12, 8, tzinfo=timezone.utc).timestamp() * 1000)
MONTHS = ["2025-12"] + [f"2026-{m:02d}" for m in range(1, 12)]
FOLLOW_DAYS = [f"2026-12-{d:02d}" for d in range(1, 8)]
ATR_MIN_PCT = 0.80
VOLUME_RATIO_MIN = 1.50
MAX_STOP_PCT = 1.50
TARGET_PCT = 0.50
COOLDOWN_MS = 15 * 60_000
MAX_HOLD_MS = 168 * 60 * 60_000
FEE_PER_SIDE = 0.00075
SLIPPAGE_PER_SIDE = 0.00020
MAX_SYMBOLS = int(os.getenv("MAX_SYMBOLS", "400"))
REJECT_COUNTS = defaultdict(int)
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "SPLED-Historical-Replay/1.0"})

def get_json(url):
    r = SESSION.get(url, timeout=30); r.raise_for_status(); return r.json()

def get_universe():
    excluded = {"USDC","FDUSD","TUSD","USDP","DAI","BUSD","USDE","USDS","USTC"}
    leveraged = __import__("re").compile(r"(UP|DOWN|BULL|BEAR|[235]L|[235]S)USDT$")
    onboard_cut = START - 86_400_000
    try:
        info = get_json("https://fapi.binance.com/fapi/v1/exchangeInfo")
        tickers = get_json("https://fapi.binance.com/fapi/v1/ticker/24hr")
        allowed = {}
        for x in info["symbols"]:
            sym = x.get("symbol", "")
            onboard = int(x.get("onboardDate") or 0)
            if (x.get("status") == "TRADING" and x.get("quoteAsset") == "USDT"
                and x.get("contractType") == "PERPETUAL" and x.get("baseAsset") not in excluded
                and not leveraged.search(sym) and (not onboard or onboard <= onboard_cut)):
                allowed[sym] = x
        rows = []
        for t in tickers:
            s = t.get("symbol")
            if s not in allowed: continue
            qv = float(t.get("quoteVolume") or 0)
            if qv < 1_000_000: continue
            pct = abs(float(t.get("priceChangePercent") or 0))
            score = pct * 0.70 + math.log1p(max(qv, 0.0)) * 0.30
            rows.append((score, qv, s))
        rows.sort(reverse=True)
        selected = [s for _,_,s in rows[:MAX_SYMBOLS]]
        print("Universe source: Binance USD-M exchangeInfo + 24h ticker", flush=True)
        return selected, rows[:MAX_SYMBOLS]
    except Exception as e:
        # GitHub-hosted runners can be served HTTP 451 by Binance's futures
        # REST API. Use a non-trading third-party market-cap/volume directory
        # only to construct a candidate symbol list; Binance Vision remains
        # the sole source of historical candle data. Archive 404s remove
        # symbols without a full test-period history.
        print(f"Binance futures discovery unavailable ({e}); using CoinGecko directory fallback", flush=True)
        coins = []
        for page in (1, 2):
            coins.extend(get_json(f"https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=250&page={page}&sparkline=false"))
        rows = []
        seen = set()
        for c in coins:
            base = str(c.get("symbol") or "").upper()
            if not base or not base.isalnum() or base in excluded or len(base) > 16:
                continue
            sym = base + "USDT"
            if leveraged.search(sym) or sym in seen:
                continue
            seen.add(sym)
            qv = float(c.get("total_volume") or 0)
            if qv < 1_000_000:
                continue
            pct = abs(float(c.get("price_change_percentage_24h") or 0))
            score = pct * 0.70 + math.log1p(max(qv, 0.0)) * 0.30
            rows.append((score, qv, sym))
        rows.sort(reverse=True)
        print(f"Universe source: CoinGecko market/volume proxy; {len(rows)} candidate pairs before Binance-archive validation", flush=True)
        return [s for _,_,s in rows[:MAX_SYMBOLS]], rows[:MAX_SYMBOLS]

def archive_url(symbol, period, daily=False):
    if daily:
        return f"https://data.binance.vision/data/futures/um/daily/klines/{symbol}/1m/{symbol}-1m-{period}.zip"
    return f"https://data.binance.vision/data/futures/um/monthly/klines/{symbol}/1m/{symbol}-1m-{period}.zip"

def download_one(item):
    symbol, period, daily = item
    dest = CACHE / f"{symbol}-{period}.zip"
    if dest.exists() and dest.stat().st_size > 100: return symbol, period, True, ""
    url = archive_url(symbol, period, daily)
    for attempt in range(5):
        try:
            r = SESSION.get(url, timeout=(20, 120))
            if r.status_code == 404:
                return symbol, period, False, "404 archive missing"
            r.raise_for_status()
            if len(r.content) < 100: raise RuntimeError("archive too small")
            dest.write_bytes(r.content)
            return symbol, period, True, ""
        except Exception as e:
            if attempt == 4: return symbol, period, False, str(e)[:180]
            time.sleep(1.5 * (attempt + 1))
    return symbol, period, False, "unknown"

def parse_zip(path, lower, upper):
    out = []
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv")]
        if not names: return out
        with z.open(names[0]) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8")
            for row in csv.reader(text):
                if len(row) < 8: continue
                try:
                    ot = int(float(row[0]))
                    if ot < lower or ot >= upper: continue
                    op, hi, lo, cl = map(float, row[1:5])
                    qv = float(row[7])
                    ct = int(float(row[6]))
                    if not all(math.isfinite(x) for x in (op,hi,lo,cl,qv)) or min(op,hi,lo,cl) <= 0: continue
                    out.append((ot, ct, op, hi, lo, cl, qv))
                except (ValueError, TypeError):
                    continue
    return out

def atr14(c, i):
    total = 0.0
    for j in range(i-13, i+1):
        pc = c[j-1][5]
        total += max(c[j][3]-c[j][4], abs(c[j][3]-pc), abs(c[j][4]-pc))
    v = total / 14.0
    return v if math.isfinite(v) and v > 0 else None

def vol_ratio(c, i):
    if i < 59: return None
    current = sum(c[j][6] for j in range(i-4, i+1))
    previous = [sum(c[i-59+b*5+k][6] for k in range(5)) for b in range(11)]
    avg = sum(previous) / 11.0
    return current / avg if avg > 0 else None

def find_signals(symbol, candles):
    signals = []
    pending = None
    last_signal = {"LONG": None, "SHORT": None}
    for i in range(74, len(candles)-1):
        t, ct, op, hi, lo, cl, qv = candles[i]
        if pending is not None:
            p = pending
            respects = lo >= p["sweep"] if p["side"] == "LONG" else hi <= p["sweep"]
            beyond = cl > p["ref"] if p["side"] == "LONG" else cl < p["ref"]
            if not (respects and beyond):
                REJECT_COUNTS["confirmation_sequence_failed"] += 1
                pending = None
                continue
            p["confirm"] += 1
            p["last_confirm_ct"] = ct
            if p["confirm"] < 2:
                continue
            # A genuine aggTrade tick arrives after this candle closes.
            # With OHLCV only, approximate its first print by next candle open.
            entry_i = i + 1
            entry = candles[entry_i][2]
            REJECT_COUNTS["two_candle_confirmations_passed"] += 1
            atr_pct = p["atr"] / entry * 100.0
            if atr_pct < ATR_MIN_PCT:
                REJECT_COUNTS["atr_minimum_rejected"] += 1
                pending = None
                continue
            last3 = candles[i-2:i+1]
            stop = (min(x[4] for x in last3) - 0.10*p["atr"]) if p["side"] == "LONG" else (max(x[3] for x in last3) + 0.10*p["atr"])
            if (p["side"] == "LONG" and stop >= entry) or (p["side"] == "SHORT" and stop <= entry):
                pending = None
                continue
            stop_pct = abs(entry-stop)/entry*100.0
            if stop_pct > MAX_STOP_PCT:
                REJECT_COUNTS["maximum_structural_stop_rejected"] += 1
                pending = None
                continue
            stop_atr_ratio = stop_pct / atr_pct if atr_pct > 0 else 0.0
            conf1 = candles[p["setup_i"] + 1]
            conf2 = candles[p["setup_i"] + 2]
            range1 = conf1[3] - conf1[4]
            range2 = conf2[3] - conf2[4]
            if range1 <= 0 or range2 <= 0:
                REJECT_COUNTS["invalid_confirmation_range_rejected"] += 1
                pending = None
                continue
            if p["side"] == "LONG":
                close_loc1 = (conf1[5] - conf1[4]) / range1
                close_loc2 = (conf2[5] - conf2[4]) / range2
                reclaim_extension_atr = (conf2[5] - p["ref"]) / p["atr"]
            else:
                close_loc1 = (conf1[3] - conf1[5]) / range1
                close_loc2 = (conf2[3] - conf2[5]) / range2
                reclaim_extension_atr = (p["ref"] - conf2[5]) / p["atr"]
            if stop_atr_ratio < 0.90:
                REJECT_COUNTS["stop_atr_ratio_rejected"] += 1
                pending = None
                continue
            if close_loc1 < 0.40 or close_loc2 < 0.40:
                REJECT_COUNTS["confirmation_close_location_rejected"] += 1
                pending = None
                continue
            if reclaim_extension_atr < 0.40:
                REJECT_COUNTS["reclaim_extension_rejected"] += 1
                pending = None
                continue
            target = entry*(1+TARGET_PCT/100.0) if p["side"] == "LONG" else entry*(1-TARGET_PCT/100.0)
            checkpoint = entry*1.003 if p["side"] == "LONG" else entry*0.997
            signals.append({
                "symbol":symbol, "side":p["side"], "entry_time":candles[entry_i][0],
                "entry":entry, "stop":stop, "target":target, "checkpoint03":checkpoint,
                "atr_pct":atr_pct, "volume_ratio":p["volume_ratio"], "stop_pct":stop_pct,
                "stop_atr_ratio":stop_atr_ratio, "confirmation_1_close_location":close_loc1,
                "confirmation_2_close_location":close_loc2, "reclaim_extension_atr":reclaim_extension_atr,
                "setup_time":candles[p["setup_i"]][0], "confirmation_time":ct
            })
            REJECT_COUNTS["refined_signals_emitted"] += 1
            last_signal[p["side"]] = candles[entry_i][0]
            pending = None
            continue

        prev_close = candles[i-1][5]
        ref = candles[i-74:i-14]    # 60 bars; last 15 observations excluded
        recent = candles[i-14:i+1]   # current completed 15m window
        ref_low = min(x[4] for x in ref)
        ref_high = max(x[3] for x in ref)
        recent_low = min(x[4] for x in recent)
        recent_high = max(x[3] for x in recent)
        is_long = recent_low < ref_low and cl > ref_low and prev_close <= ref_low
        is_short = recent_high > ref_high and cl < ref_high and prev_close >= ref_high
        if is_long == is_short: continue
        REJECT_COUNTS["sweep_reclaim_setups"] += 1
        side = "LONG" if is_long else "SHORT"
        last = last_signal[side]
        if last is not None and ct-last < COOLDOWN_MS:
            REJECT_COUNTS["same_side_cooldown_rejected"] += 1
            continue
        a = atr14(candles, i)
        vr = vol_ratio(candles, i)
        if a is None:
            REJECT_COUNTS["atr_unavailable"] += 1
            continue
        if vr is None or vr < VOLUME_RATIO_MIN:
            REJECT_COUNTS["relative_quote_volume_rejected"] += 1
            continue
        REJECT_COUNTS["base_filters_passed"] += 1
        sweep = recent_low if is_long else recent_high
        pending = {"side":side, "ref":ref_low if is_long else ref_high, "sweep":sweep,
                   "atr":a, "volume_ratio":vr, "setup_i":i, "confirm":0, "last_confirm_ct":ct}
    return signals

def evaluate(candles, s):
    # First candle evaluated is the entry minute. Ambiguous same-minute SL/TP is SL-first.
    entry_i = next((i for i,x in enumerate(candles) if x[0] == s["entry_time"]), None)
    if entry_i is None: return {"exit":"NO_ENTRY_BAR"}
    side = s["side"]; entry=s["entry"]; stop=s["stop"]; target=s["target"]; cp=s["checkpoint03"]
    stop_i = None; target_i = None; cp_before_stop = False; exit_reason = "UNRESOLVED"
    last_i = min(len(candles)-1, entry_i + int(MAX_HOLD_MS/60_000))
    for j in range(entry_i, last_i+1):
        if j > entry_i and candles[j][0] != candles[j-1][0] + 60_000:
            return {"exit":"DATA_GAP"}
        hi, lo = candles[j][3], candles[j][4]
        stop_hit = lo <= stop if side == "LONG" else hi >= stop
        target_hit = hi >= target if side == "LONG" else lo <= target
        cp_hit = hi >= cp if side == "LONG" else lo <= cp
        if stop_hit:
            stop_i = j; exit_reason = "SL"; break
        if target_hit:
            cp_before_stop = True
            target_i = j; exit_reason = "TARGET"; break
        if cp_hit: cp_before_stop = True
    exit_i = stop_i if stop_i is not None else target_i
    if exit_i is None:
        if candles[last_i][0] < candles[entry_i][0] + MAX_HOLD_MS:
            return {"exit":"INSUFFICIENT_FOLLOWUP"}
        exit_i = last_i
        exit_price = candles[exit_i][5]
    elif exit_reason == "SL":
        exit_price = stop
    else:
        exit_price = target
    s["touch03_before_sl"] = cp_before_stop
    s["exit"] = exit_reason
    s["exit_time"] = candles[exit_i][0]
    s["exit_price"] = exit_price
    s["bars_held"] = exit_i - entry_i
    s["holding_minutes"] = exit_i - entry_i
    s["gross_return_pct"] = ((exit_price-entry)/entry*100.0) * (1 if side == "LONG" else -1)
    s["round_trip_cost_pct"] = 2 * (FEE_PER_SIDE + SLIPPAGE_PER_SIDE) * 100.0
    s["net_return_pct"] = s["gross_return_pct"] - s["round_trip_cost_pct"]
    if stop_i is not None:
        for mins in (15,45,60):
            recovered = False
            for j in range(stop_i+1, min(len(candles), stop_i+mins+1)):
                hi,lo = candles[j][3],candles[j][4]
                if (hi >= cp if side == "LONG" else lo <= cp):
                    recovered = True; break
            s[f"recovery_{mins}m"] = recovered
    else:
        for mins in (15,45,60): s[f"recovery_{mins}m"] = None
    return s

def main():
    print("Discovering current USD-M perpetual universe...", flush=True)
    symbols, ranks = get_universe()
    print(f"Universe selected: {len(symbols)} symbols (top {MAX_SYMBOLS} by source discovery score)", flush=True)
    (REPORTS/"universe.json").write_text(json.dumps([{"symbol":s,"score":sc,"quote_volume":qv} for sc,qv,s in ranks], indent=2))
    items = []
    for s in symbols:
        items.extend((s,m,False) for m in MONTHS)
        items.extend((s,d,True) for d in FOLLOW_DAYS)
    print(f"Downloading {len(items)} Binance Vision archives...", flush=True)
    statuses = []
    with ThreadPoolExecutor(max_workers=18) as pool:
        futures = [pool.submit(download_one,x) for x in items]
        for n,f in enumerate(as_completed(futures),1):
            r=f.result(); statuses.append(r)
            if n%100==0 or n==len(items):
                print(f"archives {n}/{len(items)} complete", flush=True)
    failed = [x for x in statuses if not x[2]]
    (REPORTS/"download_status.json").write_text(json.dumps({"requested":len(items),"downloaded":len(items)-len(failed),"failed":failed},indent=2))
    by_symbol = defaultdict(list)
    for sym,period,ok,_ in statuses:
        if ok: by_symbol[sym].append((period, period in FOLLOW_DAYS))
    all_rows=[]; symbol_stats=[]; candle_counts={}
    print("Replaying strategy...", flush=True)
    for n,sym in enumerate(symbols,1):
        parts=[]
        for period,daily in by_symbol[sym]:
            lo = START - 86_400_000 if not daily else END
            hi = END if not daily else FOLLOW_END
            path = CACHE/f"{sym}-{period}.zip"
            if path.exists():
                try: parts.extend(parse_zip(path,lo,hi))
                except Exception as e: print(f"parse warning {sym} {period}: {e}",flush=True)
                try: path.unlink()
                except Exception: pass
        parts.sort(key=lambda x:x[0])
        # Deduplicate by candle open time in case an archive boundary overlaps.
        candles=[]; seen=set()
        for x in parts:
            if x[0] not in seen:
                candles.append(x); seen.add(x[0])
        candles.sort(key=lambda x:x[0])
        candle_counts[sym]=len(candles)
        if len(candles)<200:
            symbol_stats.append({"symbol":sym,"candles":len(candles),"signals":0,"status":"insufficient data"})
            continue
        candidates=find_signals(sym,candles)
        evaluated=[evaluate(candles,s.copy()) for s in candidates]
        valid_evaluated=[x for x in evaluated if x.get("exit") not in ("DATA_GAP", "INSUFFICIENT_FOLLOWUP", "NO_ENTRY_BAR")]
        REJECT_COUNTS["outcome_data_rejected"] += len(evaluated) - len(valid_evaluated)
        all_rows.extend(valid_evaluated)
        symbol_stats.append({"symbol":sym,"candles":len(candles),"signals":len(evaluated),"status":"ok"})
        if n%25==0 or n==len(symbols):
            print(f"symbols {n}/{len(symbols)}; current signals {len(all_rows)}",flush=True)
    # Report metrics
    total=len(all_rows)
    sl=[x for x in all_rows if x.get("exit")=="SL"]
    tp=[x for x in all_rows if x.get("exit")=="TARGET"]
    unresolved=[x for x in all_rows if x.get("exit")=="OPEN_AT_DATA_END"]
    before=sum(bool(x.get("touch03_before_sl")) for x in all_rows)
    sl_without_cp=[x for x in sl if not x.get("touch03_before_sl")]
    unresolved = [x for x in all_rows if x.get("exit")=="UNRESOLVED"]
    metrics={
        "signals":total, "signals_with_sl_exit":len(sl), "target_hit_before_sl":len(tp),
        "unresolved_at_168h_or_data_end":len(unresolved),
        "average_holding_minutes":round(sum(x.get("holding_minutes",0) for x in all_rows)/total,2) if total else None,
        "average_gross_return_pct":round(sum(x.get("gross_return_pct",0) for x in all_rows)/total,4) if total else None,
        "average_net_return_pct":round(sum(x.get("net_return_pct",0) for x in all_rows)/total,4) if total else None,
        "expectancy_net_pct":round(sum(x.get("net_return_pct",0) for x in all_rows)/total,4) if total else None,
        "profit_factor_net":round(sum(max(x.get("net_return_pct",0),0) for x in all_rows)/abs(sum(min(x.get("net_return_pct",0),0) for x in all_rows)),4) if sum(min(x.get("net_return_pct",0),0) for x in all_rows) else None,
        "touch_0_3pct_before_sl":before,
        "touch_0_3pct_before_sl_pct":round(before/total*100,2) if total else None,
        "target_hit_pct":round(len(tp)/total*100,2) if total else None,
        "sl_hit_pct":round(len(sl)/total*100,2) if total else None,
        "sl_trades_recover_0_3pct_after_sl":{},
        "sl_trades_without_pre_sl_0_3_recover_after_sl":{},
    }
    for mins in (15,45,60):
        vals=[x.get(f"recovery_{mins}m") for x in sl]
        vals=[v for v in vals if v is not None]
        metrics["sl_trades_recover_0_3pct_after_sl"][f"{mins}m"]={
            "count":sum(vals),"denominator":len(vals),"pct":round(sum(vals)/len(vals)*100,2) if vals else None}
        vals2=[x.get(f"recovery_{mins}m") for x in sl_without_cp]
        vals2=[v for v in vals2 if v is not None]
        metrics["sl_trades_without_pre_sl_0_3_recover_after_sl"][f"{mins}m"]={
            "count":sum(vals2),"denominator":len(vals2),"pct":round(sum(vals2)/len(vals2)*100,2) if vals2 else None}
    metrics["candidate_filter_audit"] = dict(REJECT_COUNTS)
    metrics["fees_and_slippage_assumption"]={"fee_per_side_pct":FEE_PER_SIDE*100,"slippage_per_side_pct":SLIPPAGE_PER_SIDE*100,
        "note":"Price-touch statistics are gross path outcomes; fees/slippage do not change whether market price touched a level."}
    metrics["methodology"]={
        "strategy_version":"SPLED Sweep-Reclaim Refined v1.0",
        "market":"Binance USD-M USDT perpetual futures","signal_period_utc":["2025-12-01","2026-11-30"],
        "signal_window_days":365,"followup_data_through":"2026-12-07","max_outcome_horizon_hours":168,
        "universe_size":len(symbols),"universe_selection":"current source-style discovery score among currently trading contracts; contracts listed before test start",
        "strategy":"PDF-locked SPLED Sweep-Reclaim Refined v1.0: 60-bar reference range; 15-bar sweep range; ATR14 >= 0.80%; completed 5m quote-volume ratio >= 1.50; exactly two consecutive 1m confirmations; structural stop <= 1.50%; stop/ATR >= 0.90; both confirmation close-locations >= 0.40; second-confirmation reclaim extension >= 0.40 ATR; same-side cooldown 15m; fixed 0.50% target; 0.30% touch measured only",
        "entry_proxy":"first 1m open after second confirmation; live app actually enters on first aggTrade after confirmation close",
        "intrabar_rule":"if the 1m candle spans SL and target/checkpoint, classify SL first; recovery windows start after the SL candle",
        "portfolio":"raw strategy signals before global position/collateral/daily-loss admission; no portfolio slot queue simulated",
        "data_gaps":"only available Binance Vision 1m klines are replayed; inspect symbol_stats/download_status for gaps"
    }
    report={"metrics":metrics,"symbol_stats":symbol_stats,"archive_status":{"requested":len(items),"downloaded":len(items)-len(failed),"failed":len(failed)}}
    (REPORTS/"summary.json").write_text(json.dumps(report,indent=2))
    fields=["symbol","side","setup_time","entry_time","entry","stop","target","checkpoint03","atr_pct","volume_ratio","stop_pct","stop_atr_ratio","confirmation_1_close_location","confirmation_2_close_location","reclaim_extension_atr","exit","exit_time","exit_price","bars_held","holding_minutes","gross_return_pct","round_trip_cost_pct","net_return_pct","touch03_before_sl","recovery_15m","recovery_45m","recovery_60m"]
    with (REPORTS/"signals.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
        for x in all_rows: w.writerow({k:x.get(k) for k in fields})
    (REPORTS/"symbol_stats.json").write_text(json.dumps(symbol_stats,indent=2))
    print(json.dumps(metrics,indent=2),flush=True)
    print(f"TOTAL_SIGNALS={total}",flush=True)
    if total < 400: print("WARNING: fewer than 400 signals; do not treat as satisfying the requested sample.",flush=True)

if __name__=="__main__":
    main()
