#!/usr/bin/env python3
"""Isolated #70 liquidity/order-flow replay.

Keeps the original #70 signal generator, fixed close-price entry, ATR stop and
0.70% target unchanged. Adds historical 1m taker-flow, archived book depth,
USD-M metrics, funding, VWAP, volume profile and sweep/reclaim confirmation.
The replay is event-based, not a portfolio/PnL simulation.
"""
import argparse, bisect, concurrent.futures, csv, io, json, math, os, time, urllib.error, urllib.request, zipfile
from collections import defaultdict
from datetime import datetime, timezone, timedelta, date

import run70_historical_replay as base

ROOT = "https://data.binance.vision/data/futures/um"
BANDS = [0.2, 1.0, 2.0, 3.0, 4.0, 5.0]
HORIZON_MS = 24 * 60 * 60 * 1000
MINUTE_MS = 60 * 1000
METRIC_SHIFT_MS = 5 * MINUTE_MS


def get_zip(url, attempts=4):
    last = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "SPLED-Run70-LiquidityReplay/1.0"})
            with urllib.request.urlopen(req, timeout=50) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            last = e
        except Exception as e:
            last = e
        time.sleep(min(8, 1.5 ** i))
    raise RuntimeError(f"download failed: {url}: {last}")


def zip_csv_rows(payload):
    if not payload:
        return []
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        if not names:
            return []
        raw = z.open(names[0]).read().decode("utf-8-sig", errors="replace")
    return list(csv.reader(io.StringIO(raw)))


def parse_kline_rows(payload, start_ms, end_ms):
    out = []
    for r in zip_csv_rows(payload):
        if len(r) < 11 or not r[0].strip().isdigit():
            continue
        ts = int(r[0])
        if ts > 10**15:
            ts //= 1000
        if ts < start_ms - 2*MINUTE_MS or ts > end_ms:
            continue
        try:
            close_ts = int(r[6])
            if close_ts > 10**15:
                close_ts //= 1000
            if close_ts > end_ms:
                continue
            out.append((ts, float(r[1]), float(r[2]), float(r[3]), float(r[4]),
                        float(r[5]), close_ts, float(r[7]), int(float(r[8])),
                        float(r[9]), float(r[10])))
        except (ValueError, IndexError):
            continue
    return out


def month_iter(first, last):
    m = date(first.year, first.month, 1)
    while m <= last:
        yield m
        m = date(m.year + (m.month == 12), (m.month % 12) + 1, 1)


def fetch_1m_history(symbol, start_ms, end_ms):
    first = datetime.fromtimestamp(start_ms/1000, timezone.utc).date()
    last = datetime.fromtimestamp(end_ms/1000, timezone.utc).date()
    all_rows = []
    for m in month_iter(first, last):
        monthly = f"{ROOT}/monthly/klines/{symbol}/1m/{symbol}-1m-{m.year}-{m.month:02d}.zip"
        payload = get_zip(monthly)
        if payload:
            a = int(datetime(m.year, m.month, 1, tzinfo=timezone.utc).timestamp()*1000)
            nxt = date(m.year + (m.month == 12), (m.month % 12) + 1, 1)
            b = int(datetime(nxt.year, nxt.month, nxt.day, tzinfo=timezone.utc).timestamp()*1000)-1
            all_rows.extend(parse_kline_rows(payload, max(start_ms, a), min(end_ms, b)))
        else:
            d = max(first, m)
            nxt = date(m.year + (m.month == 12), (m.month % 12) + 1, 1)
            stop = min(last, nxt - timedelta(days=1))
            while d <= stop:
                u = f"{ROOT}/daily/klines/{symbol}/1m/{symbol}-1m-{d.isoformat()}.zip"
                all_rows.extend(parse_kline_rows(get_zip(u), start_ms, end_ms))
                d += timedelta(days=1)
    dedup = {r[0]: r for r in all_rows}
    return [dedup[k] for k in sorted(dedup)]


def parse_timestamp(s):
    dt = datetime.strptime(s.strip(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return int(dt.timestamp()*1000)


def fetch_bookdepth_day(symbol, day):
    u = f"{ROOT}/daily/bookDepth/{symbol}/{symbol}-bookDepth-{day.isoformat()}.zip"
    payload = get_zip(u)
    by_band = defaultdict(list)
    rows = zip_csv_rows(payload)
    if not rows:
        return by_band
    header = [x.strip().lower() for x in rows[0]]
    if "timestamp" not in header:
        return by_band
    ix = {k: header.index(k) for k in ("timestamp","percentage","notional") if k in header}
    for r in rows[1:]:
        try:
            ts = parse_timestamp(r[ix["timestamp"]])
            band = round(float(r[ix["percentage"]]), 1)
            notional = float(r[ix["notional"]])
            if -5 <= band <= 5:
                by_band[band].append((ts, notional))
        except (ValueError, KeyError, IndexError):
            continue
    for band in by_band:
        by_band[band].sort()
    return by_band


def band_value(series, ts):
    times = [x[0] for x in series]
    i = bisect.bisect_right(times, ts)-1
    if i < 0:
        return None, False
    value = series[i][1]
    lo = bisect.bisect_left(times, ts-30*MINUTE_MS)
    recent = [x[1] for x in series[lo:i+1]]
    # 30-second bookDepth series should contain many distinct values.
    # This rejects the known frozen inner ask-side archive bands.
    valid = len(recent) >= 8 and len(set(round(x, 8) for x in recent)) >= 6
    return value, valid


def book_at(bands, ts, side):
    for level in BANDS:
        bid, bid_ok = band_value(bands.get(-level, []), ts)
        ask, ask_ok = band_value(bands.get(level, []), ts)
        if bid_ok and ask_ok and bid is not None and ask is not None and bid+ask > 0:
            raw = (bid-ask)/(bid+ask)
            return raw * (1 if side == "LONG" else -1), level, True
    return None, None, False


def fetch_metrics_day(symbol, day):
    u = f"{ROOT}/daily/metrics/{symbol}/{symbol}-metrics-{day.isoformat()}.zip"
    rows = zip_csv_rows(get_zip(u))
    if not rows:
        return []
    header = [x.strip() for x in rows[0]]
    out = []
    for r in rows[1:]:
        if len(r) < len(header):
            continue
        x = dict(zip(header, r))
        try:
            t = parse_timestamp(x["create_time"])
            # For UM metrics from 2026-06-25, snapshots/flow are available
            # at create_time + 5 minutes; use that effective time to avoid leak.
            if t >= int(datetime(2026,6,25,tzinfo=timezone.utc).timestamp()*1000):
                t += METRIC_SHIFT_MS
            oi = float(x.get("sum_open_interest", "nan"))
            taker_ratio = float(x.get("sum_taker_long_short_vol_ratio", "nan"))
            top_ratio = float(x.get("sum_toptrader_long_short_ratio", "nan"))
            global_ratio = float(x.get("count_long_short_ratio", "nan"))
            out.append((t, oi, taker_ratio, top_ratio, global_ratio))
        except (ValueError, KeyError):
            continue
    return sorted(out)


def fetch_funding(symbol, months):
    all_rows = []
    for m in months:
        u = f"{ROOT}/monthly/fundingRate/{symbol}/{symbol}-fundingRate-{m.year}-{m.month:02d}.zip"
        rows = zip_csv_rows(get_zip(u))
        if not rows:
            continue
        header = [x.strip() for x in rows[0]]
        if "calc_time" not in header:
            continue
        for r in rows[1:]:
            try:
                x = dict(zip(header, r))
                t = int(float(x["calc_time"]))
                all_rows.append((t, float(x["last_funding_rate"])))
            except (ValueError, KeyError, IndexError):
                continue
    return sorted(set(all_rows))


def latest_metric(rows, ts):
    times = [x[0] for x in rows]
    i = bisect.bisect_right(times, ts)-1
    if i < 0:
        return None
    cur = rows[i]
    j = bisect.bisect_right(times, ts-15*MINUTE_MS)-1
    oi_change = None
    if j >= 0 and cur[1] > 0 and rows[j][1] > 0:
        oi_change = (cur[1]/rows[j][1]-1.0)*100.0
    return {"oi_change_15m_pct": oi_change, "taker_ratio": cur[2],
            "top_ls_ratio": cur[3], "global_ls_ratio": cur[4]}


def latest_funding(rows, ts):
    times = [x[0] for x in rows]
    i = bisect.bisect_right(times, ts)-1
    return rows[i][1] if i >= 0 else None


def minute_features(rows, close_times, ts, sig):
    i = bisect.bisect_right(close_times, ts)-1
    if i < 60:
        return {"minute_data_ok": False}
    hist = rows[max(0, i-239):i+1]
    side_sign = 1.0 if sig["side"] == "LONG" else -1.0
    def flow(n):
        part = rows[max(0, i-n+1):i+1]
        qv = sum(x[7] for x in part)
        buy = sum(x[10] for x in part)
        return ((2.0*buy-qv)/qv) if qv > 0 else None
    last60 = rows[max(0,i-59):i+1]
    volume = sum(x[5] for x in last60)
    vwap = sum(((x[2]+x[3]+x[4])/3.0)*x[5] for x in last60)/volume if volume > 0 else None
    step = sig["entry"]*0.001
    bins = defaultdict(float)
    for x in hist:
        bins[round(x[4]/step)] += x[5]
    poc_bin = max(bins, key=bins.get) if bins else None
    poc = poc_bin*step if poc_bin is not None else None
    prior = rows[max(0,i-59):max(0,i-14)]
    recent = rows[max(0,i-14):i+1]
    sweep = False
    if prior and recent:
        prior_low = min(x[3] for x in prior); prior_high = max(x[2] for x in prior)
        recent_low = min(x[3] for x in recent); recent_high = max(x[2] for x in recent)
        close = rows[i][4]
        if sig["side"] == "LONG":
            sweep = recent_low < prior_low and close > prior_low
        else:
            sweep = recent_high > prior_high and close < prior_high
    return {
        "minute_data_ok": True,
        "flow5": flow(5), "flow15": flow(15), "flow60": flow(60),
        "vwap": vwap, "vwap_aligned_pct": side_sign*(sig["entry"]-vwap)/sig["entry"]*100 if vwap else None,
        "poc": poc, "poc_aligned_pct": side_sign*(sig["entry"]-poc)/sig["entry"]*100 if poc else None,
        "sweep_reclaim": sweep,
        "minute_close_time": close_times[i]
    }


def micro_score(sig, minute, book, metric, funding):
    side = sig["side"]
    sign = 1.0 if side == "LONG" else -1.0
    flow5 = minute.get("flow5")
    flow15 = minute.get("flow15")
    flow5a = flow5*sign if flow5 is not None else None
    flow15a = flow15*sign if flow15 is not None else None
    booka, level, book_ok = book
    oi = metric.get("oi_change_15m_pct") if metric else None
    top = metric.get("top_ls_ratio") if metric else None
    checks = {
        "taker_flow_5m": flow5a is not None and flow5a >= 0.03,
        "taker_flow_15m": flow15a is not None and flow15a >= 0.02,
        "depth_imbalance": book_ok and booka is not None and booka >= 0.05,
        "oi_plus_directional_flow": oi is not None and oi >= 0.05 and flow15a is not None and flow15a > 0,
        "vwap_location": minute.get("vwap_aligned_pct") is not None and minute["vwap_aligned_pct"] >= 0,
        "volume_profile_poc": minute.get("poc_aligned_pct") is not None and minute["poc_aligned_pct"] >= 0,
        "sweep_reclaim": bool(minute.get("sweep_reclaim")),
        "positioning_not_extreme": top is None or (top < 2.5 if side == "LONG" else top > 0.4),
    }
    available = sum(1 for k in checks if k != "depth_imbalance" or book_ok)
    score = sum(bool(v) for v in checks.values())
    crowded_funding = funding is not None and ((side == "LONG" and funding > 0.0015) or (side == "SHORT" and funding < -0.0015))
    # Keep a valid, current depth observation mandatory. Directional flow and
    # the book must not be strongly opposed. Remaining conditions form a vote.
     # Experimental false-breakdown detector; test-only, sampled at/before decision time.
    pass_gate = (bool(minute.get("sweep_reclaim")) and
                 flow5a is not None and flow5a >= 0.0)
    return {
        "micro_score": score, "micro_available": available, "micro_pass": pass_gate,
        "micro_checks": checks, "book_imbalance_aligned": booka, "book_band_pct": level,
        "book_valid": book_ok, "oi_change_15m_pct": oi, "top_ls_ratio": top,
        "funding_rate": funding, "crowded_funding": crowded_funding,
        "flow5_aligned": flow5a, "flow15_aligned": flow15a
    }


def outcome_1m(sig, rows, close_times, ts):
    i = bisect.bisect_right(close_times, ts)-1
    if i < 0 or i+1 >= len(rows) or close_times[-1] < ts+HORIZON_MS-2*MINUTE_MS:
        return {"coverage_ok": False}
    entry = sig["entry"]
    side = sig["side"]
    stop = entry*(1-sig["stop_pct"]/100 if side == "LONG" else 1+sig["stop_pct"]/100)
    p03 = entry*(1.003 if side == "LONG" else 0.997)
    target = entry*(1.007 if side == "LONG" else 0.993)
    touch03 = target_before = sl_first = False
    post03 = post_target = False
    t03 = ttarget = tsl = None
    for j in range(i+1, len(rows)):
        if close_times[j] > ts+HORIZON_MS:
            break
        r = rows[j]
        stop_now = r[3] <= stop if side == "LONG" else r[2] >= stop
        fav03 = r[2] >= p03 if side == "LONG" else r[3] <= p03
        favtarget = r[2] >= target if side == "LONG" else r[3] <= target
        if stop_now and not sl_first and not target_before:
            sl_first = True
            tsl = (close_times[j]-ts)//MINUTE_MS
            # Do not count same-minute favourable/stop collisions as favourable first.
            continue
        if sl_first:
            if fav03 and not post03:
                post03 = True
            if favtarget and not post_target:
                post_target = True
            continue
        if fav03 and not touch03:
            touch03 = True
            t03 = (close_times[j]-ts)//MINUTE_MS
        if favtarget and not target_before:
            target_before = True
            ttarget = (close_times[j]-ts)//MINUTE_MS
            break
    if sl_first:
        status = "SL_FIRST"
    elif target_before:
        status = "TARGET_BEFORE_SL"
    elif touch03:
        status = "PLUS_0_3_BEFORE_SL_UNRESOLVED"
    else:
        status = "UNRESOLVED"
    return {"coverage_ok": True, "touch_03_before_sl": touch03,
            "target_before_sl": target_before, "sl_first": sl_first,
            "post_sl_touch_03": post03, "post_sl_target": post_target,
            "status": status, "minutes_to_03": t03,
            "minutes_to_target": ttarget, "minutes_to_sl": tsl}


def generate_events(symbols, data15, test_start, decision_end, top_signals):
    agg = {s: {"1h": base.aggregate(r, 60*60*1000), "4h": base.aggregate(r, 4*60*60*1000)} for s,r in data15.items()}
    close15 = {s:[r[6] for r in data15[s]] for s in symbols}
    close1 = {s:[r[6] for r in agg[s]["1h"]] for s in symbols}
    close4 = {s:[r[6] for r in agg[s]["4h"]] for s in symbols}
    btc1 = agg["BTCUSDT"]["1h"]
    btc_closes = [r[4] for r in btc1]; btc_times = [r[6] for r in btc1]
    timeline = sorted({r[6] for s in symbols for r in data15[s] if test_start <= r[6] <= decision_end})
    events = []
    for count, ts in enumerate(timeline,1):
        bi = bisect.bisect_right(btc_times, ts)-1
        if bi < 21: regime = "UNKNOWN"
        else:
            bc = btc_closes[max(0,bi-79):bi+1]
            ef, es = base.ema(bc,9), base.ema(bc,21)
            regime = "BULL" if ef > es*1.001 else ("BEAR" if ef < es*0.999 else "SIDEWAYS")
        candidates = []
        for s in symbols:
            rows = data15[s]; i = bisect.bisect_left(close15[s], ts)
            if i < 119 or i >= len(rows) or rows[i][6] != ts:
                continue
            r15 = rows[max(0,i-119):i+1]
            a1 = agg[s]["1h"]; a4 = agg[s]["4h"]
            j1 = bisect.bisect_right(close1[s],ts); j4 = bisect.bisect_right(close4[s],ts)
            c1 = a1[max(0,j1-70):j1]; c4 = a4[max(0,j4-70):j4]
            if len(c1)<30 or len(c4)<30:
                continue
            change = (r15[-1][4]/r15[-97][1]-1.0)*100.0
            sig = base.build_signal(s,r15,c1,c4,change,regime)
            if sig and sig["score"] >= 55:
                candidates.append((sig,ts))
        candidates.sort(key=lambda x:x[0]["score"], reverse=True)
        for sig, t in candidates[:top_signals]:
            events.append({"ts":t, **sig})
        if count % 500 == 0:
            print(f"Signal scan {count}/{len(timeline)}; events={len(events)}", flush=True)
    return events


def summarize(rows, label):
    n = len(rows)
    if not n:
        return {"label":label,"n":0}
    n03 = sum(bool(x["touch_03_before_sl"]) for x in rows)
    nt = sum(bool(x["target_before_sl"]) for x in rows)
    ns = sum(bool(x["sl_first"]) for x in rows)
    unresolved = sum(x["status"] in ("UNRESOLVED","PLUS_0_3_BEFORE_SL_UNRESOLVED") for x in rows)
    sl_rows = [x for x in rows if x["sl_first"]]
    p03 = sum(bool(x["post_sl_touch_03"]) for x in sl_rows)
    pt = sum(bool(x["post_sl_target"]) for x in sl_rows)
    times = [x["minutes_to_03"] for x in rows if x["touch_03_before_sl"] and x["minutes_to_03"] is not None]
    pct = lambda x,d: 100.0*x/d if d else 0.0
    return {
        "label":label,"n":n,
        "plus_0_3_before_sl":n03,"plus_0_3_before_sl_pct":pct(n03,n),
        "target_before_sl":nt,"target_before_sl_pct":pct(nt,n),
        "sl_first":ns,"sl_first_pct":pct(ns,n),
        "unresolved":unresolved,"unresolved_pct":pct(unresolved,n),
        "sl_first_then_plus_0_3":p03,"sl_first_then_plus_0_3_pct_of_sl_first":pct(p03,len(sl_rows)),
        "sl_first_then_target":pt,"sl_first_then_target_pct_of_sl_first":pct(pt,len(sl_rows)),
        "sl_first_events":len(sl_rows),
        "avg_minutes_to_plus_0_3_before_sl":sum(times)/len(times) if times else None
    }


def fmt(v, digits=2):
    return "n/a" if v is None else f"{v:.{digits}f}"


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--days",type=int,default=90)
    ap.add_argument("--symbols",type=int,default=25)
    ap.add_argument("--top-signals",type=int,default=7)
    ap.add_argument("--output",default="run70_liquidity_report")
    args=ap.parse_args()
    os.makedirs(args.output,exist_ok=True)
    today=datetime.now(timezone.utc).date()
    data_end=int(datetime.combine(today-timedelta(days=1),datetime.max.time(),timezone.utc).timestamp()*1000)
    data_end=(data_end//base.INTERVAL_MS)*base.INTERVAL_MS+base.INTERVAL_MS-1
    test_start=data_end-args.days*24*60*60*1000
    decision_end=data_end-HORIZON_MS
    fetch_start=test_start-15*24*60*60*1000
    symbols,_,_=base.load_universe(args.symbols)
    print(f"Loading #70 baseline candles for {len(symbols)} symbols",flush=True)
    data15={}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        fut={pool.submit(base.fetch_15m,s,fetch_start,data_end):s for s in symbols}
        for f in concurrent.futures.as_completed(fut):
            s=fut[f]
            try:
                r=f.result()
                if len(r)>=120:
                    data15[s]=r
                    print(f"15m {s}: {len(r)} bars",flush=True)
            except Exception as e:
                print(f"15m skipped {s}: {e}",flush=True)
    if "BTCUSDT" not in data15:
        raise RuntimeError("BTCUSDT 15m source unavailable")
    symbols=[s for s in symbols if s in data15]
    events=generate_events(symbols,data15,test_start,decision_end,args.top_signals)
    if not events:
        raise RuntimeError("No baseline #70 events generated")
    by_symbol_day=defaultdict(list)
    for e in events:
        d=datetime.fromtimestamp(e["ts"]/1000,timezone.utc).date()
        by_symbol_day[(e["symbol"],d)].append(e)
    symbols_with_events=sorted({e["symbol"] for e in events})
    print(f"Baseline #70 events: {len(events)}; symbols with signals: {len(symbols_with_events)}",flush=True)

    # Download 1m bars per symbol. Monthly archives are used when published;
    # the current incomplete month falls back to daily archives.
    minute_data={}
    minute_start=test_start-2*60*60*1000
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        fut={pool.submit(fetch_1m_history,s,minute_start,data_end):s for s in symbols_with_events}
        for f in concurrent.futures.as_completed(fut):
            s=fut[f]
            try:
                r=f.result()
                minute_data[s]=r
                print(f"1m {s}: {len(r)} bars",flush=True)
            except Exception as e:
                print(f"1m skipped {s}: {e}",flush=True)
    minute_times={s:[x[6] for x in r] for s,r in minute_data.items()}

    # Market-structure archive features are sampled strictly at/before signal time.
    feature_data={}
    keys=list(by_symbol_day.keys())
    def get_day_data(key):
        s,d=key
        return key,fetch_bookdepth_day(s,d),fetch_metrics_day(s,d)
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        fut=[pool.submit(get_day_data,k) for k in keys]
        for count,f in enumerate(concurrent.futures.as_completed(fut),1):
            key,bands,metrics=f.result()
            s,d=key
            mm=minute_data.get(s,[])
            mt=minute_times.get(s,[])
            fund=None
            # funding is added in a separate low-volume monthly pass below
            for e in by_symbol_day[key]:
                ts=e["ts"]
                mi=minute_features(mm,mt,ts,e) if mm else {"minute_data_ok":False}
                book=book_at(bands,ts,e["side"])
                met=latest_metric(metrics,ts)
                feature_data[id(e)]={"minute":mi,"book":book,"metric":met}
            if count%100==0:
                print(f"Depth/metrics processed {count}/{len(keys)} symbol-days",flush=True)

    months=list(month_iter(datetime.fromtimestamp(test_start/1000,timezone.utc).date(),
                           datetime.fromtimestamp(data_end/1000,timezone.utc).date()))
    funding_data={}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        fut={pool.submit(fetch_funding,s,months):s for s in symbols_with_events}
        for f in concurrent.futures.as_completed(fut):
            s=fut[f]
            try: funding_data[s]=f.result()
            except Exception as e:
                print(f"funding skipped {s}: {e}",flush=True)

    baseline=[]; experimental=[]; rejected=[]; book_fallbacks=defaultdict(int); no_minute=0
    for e in events:
        s=e["symbol"]; ts=e["ts"]
        minute=feature_data.get(id(e),{}).get("minute",{"minute_data_ok":False})
        book=feature_data.get(id(e),{}).get("book",(None,None,False))
        metric=feature_data.get(id(e),{}).get("metric")
        funding=latest_funding(funding_data.get(s,[]),ts)
        m=micro_score(e,minute,book,metric,funding)
        if book[2]:
            book_fallbacks[str(book[1])]+=1
        if not minute.get("minute_data_ok"):
            no_minute+=1
        mm=minute_data.get(s,[]); mt=minute_times.get(s,[])
        outcome=outcome_1m(e,mm,mt,ts) if mm else {"coverage_ok":False}
        row={
            "decision_time_utc":datetime.fromtimestamp(ts/1000,timezone.utc).isoformat(),
            "symbol":s,"side":e["side"],"base_score":e["score"],"entry":e["entry"],
            "stop":e["stop"],"target":e["target"],"stop_pct":e["stop_pct"],
            "rsi":e["rsi"],"atr_pct":e["atr_pct"],"vol_ratio":e["vol_ratio"],
            **m,**minute,**outcome
        }
        if not outcome.get("coverage_ok"):
            continue
        baseline.append(row)
        if m["micro_pass"]:
            experimental.append(row)
        else:
            rejected.append(row)

    # Chronological holdout: last third of the signal window is kept untouched.
    holdout_start=test_start+int(args.days*2/3)*24*60*60*1000
    base_hold=[x for x in baseline if int(datetime.fromisoformat(x["decision_time_utc"]).timestamp()*1000)>=holdout_start]
    exp_hold=[x for x in experimental if int(datetime.fromisoformat(x["decision_time_utc"]).timestamp()*1000)>=holdout_start]
    bsum=summarize(baseline,"#70 baseline")
    esum=summarize(experimental,"#70 + liquidity intelligence")
    bhold=summarize(base_hold,"Baseline holdout (last third)")
    ehold=summarize(exp_hold,"Experimental holdout (last third)")

    checks=defaultdict(int)
    for r in baseline:
        for k,v in r["micro_checks"].items():
            if v: checks[k]+=1
    total=len(baseline)
    report=[
        "# SPLED #70 — USD-M liquidity-intelligence replay","",
        f"- Data window: {datetime.fromtimestamp(test_start/1000,timezone.utc).isoformat()} to {datetime.fromtimestamp(data_end/1000,timezone.utc).isoformat()} UTC",
        f"- Decision window: last {args.days} days, with a fixed 24-hour forward outcome horizon",
        f"- Symbols with baseline signals: {len(symbols_with_events)}",
        "- Base signal engine: existing isolated #70 six-vote logic unchanged; fixed entry at completed 15m close; original ATR stop formula; 0.70% target; same top-7 cap",
        "- Additional data: Binance 1m Futures klines (taker-buy quote volume), historical bookDepth, 5m futures metrics, monthly funding rates",
        "- Extra indicators: taker-flow delta (5m/15m/60m), bid/ask depth imbalance, OI change, top-trader positioning, funding crowding, rolling VWAP, 4h volume-profile POC, sweep/reclaim",
        "- Entry, planned SL and target are not moved by the intelligence layer; it only accepts/rejects #70 candidates",
        "- Historical USD-M liquidation-event archive was not available in the public dataset used; liquidation-stream events are therefore not fabricated or included",
        "- Full level-by-level L2 replay is not available from bookDepth; bookDepth is a 30-second notional-depth snapshot by percentage band, not a reconstructed queue/order book",
        "- Stale depth bands are rejected using a trailing 30-minute uniqueness check; the script falls back to the next usable symmetric band",
        "- USD-M metrics timestamps from 2026-06-25 are shifted by +5 minutes before use to reflect the archive's changed timestamp convention",
        "",
        "## Main results","",
        "| Metric | #70 baseline | #70 + liquidity intelligence |",
        "|---|---:|---:|",
        f"| Events | {bsum.get('n',0)} | {esum.get('n',0)} |",
        f"| +0.30% before SL | {bsum.get('plus_0_3_before_sl',0)} ({fmt(bsum.get('plus_0_3_before_sl_pct'))}%) | {esum.get('plus_0_3_before_sl',0)} ({fmt(esum.get('plus_0_3_before_sl_pct'))}%) |",
        f"| +0.70% target before SL | {bsum.get('target_before_sl',0)} ({fmt(bsum.get('target_before_sl_pct'))}%) | {esum.get('target_before_sl',0)} ({fmt(esum.get('target_before_sl_pct'))}%) |",
        f"| SL first | {bsum.get('sl_first',0)} ({fmt(bsum.get('sl_first_pct'))}%) | {esum.get('sl_first',0)} ({fmt(esum.get('sl_first_pct'))}%) |",
        f"| SL first, then +0.30% | {bsum.get('sl_first_then_plus_0_3',0)} ({fmt(bsum.get('sl_first_then_plus_0_3_pct_of_sl_first'))}% of SL-first) | {esum.get('sl_first_then_plus_0_3',0)} ({fmt(esum.get('sl_first_then_plus_0_3_pct_of_sl_first'))}% of SL-first) |",
        f"| SL first, then +0.70% target | {bsum.get('sl_first_then_target',0)} ({fmt(bsum.get('sl_first_then_target_pct_of_sl_first'))}% of SL-first) | {esum.get('sl_first_then_target',0)} ({fmt(esum.get('sl_first_then_target_pct_of_sl_first'))}% of SL-first) |",
        f"| Average minutes to +0.30% (before SL) | {fmt(bsum.get('avg_minutes_to_plus_0_3_before_sl'))} | {fmt(esum.get('avg_minutes_to_plus_0_3_before_sl'))} |",
        "",
        "## Chronological holdout (last third; no rule tuning on this period)","",
        "| Metric | #70 baseline | Experimental |",
        "|---|---:|---:|",
        f"| Events | {bhold.get('n',0)} | {ehold.get('n',0)} |",
        f"| +0.30% before SL | {bhold.get('plus_0_3_before_sl',0)} ({fmt(bhold.get('plus_0_3_before_sl_pct'))}%) | {ehold.get('plus_0_3_before_sl',0)} ({fmt(ehold.get('plus_0_3_before_sl_pct'))}%) |",
        f"| Target before SL | {bhold.get('target_before_sl',0)} ({fmt(bhold.get('target_before_sl_pct'))}%) | {ehold.get('target_before_sl',0)} ({fmt(ehold.get('target_before_sl_pct'))}%) |",
        f"| SL first | {bhold.get('sl_first',0)} ({fmt(bhold.get('sl_first_pct'))}%) | {ehold.get('sl_first',0)} ({fmt(ehold.get('sl_first_pct'))}%) |",
        f"| SL first then +0.30% | {bhold.get('sl_first_then_plus_0_3',0)} ({fmt(bhold.get('sl_first_then_plus_0_3_pct_of_sl_first'))}% of SL-first) | {ehold.get('sl_first_then_plus_0_3',0)} ({fmt(ehold.get('sl_first_then_plus_0_3_pct_of_sl_first'))}% of SL-first) |",
        f"| SL first then target | {bhold.get('sl_first_then_target',0)} ({fmt(bhold.get('sl_first_then_target_pct_of_sl_first'))}% of SL-first) | {ehold.get('sl_first_then_target',0)} ({fmt(ehold.get('sl_first_then_target_pct_of_sl_first'))}% of SL-first) |",
        "",
        "## Rejection and feature diagnostics","",
        f"- Baseline events rejected by intelligence: **{len(rejected)}**",
        f"- Accepted experimental events: **{len(experimental)}**",
        f"- Baseline events with missing 1m feature window: **{no_minute}** (excluded from outcome comparison)",
        f"- Usable book-depth band fallback counts: **{dict(book_fallbacks)}**",
        "- Positive feature checks by name:",
    ]
    for k,v in sorted(checks.items()):
        report.append(f"  - {k}: {v}/{total} ({fmt(100*v/total if total else 0)}%)")
    report += [
        "",
        "## Interpretation and limits","",
        "This is a signal-event replay, not a 7-slot portfolio simulation. Repeated signals are separate events. A fixed 24-hour horizon is used for every event; outcomes after that horizon are not counted. The 1-minute OHLC bars are used for outcome ordering, so trades inside the same 1-minute candle remain ambiguous and are conservatively counted as SL first if both SL and favourable levels are touched.",
        "Taker-flow is derived from 1m kline taker-buy quote volume, not tick-by-tick aggTrades CVD. Historical bookDepth is sampled at/before the decision time; no full L2 queue or exact spread is inferred. Public USD-M liquidation event history was not used. This report does not establish live fill quality, fees, slippage, portfolio PnL or guaranteed accuracy.",
        "The experimental layer is an entry filter only. It does not change the #70 entry price, stop distance, target distance, or Android APK. The same 90-day history includes exploratory aggregate results; the last-third chronological holdout is the more important check. Do not promote to APK unless the holdout has enough samples and improves both the desired touch/target metrics without simply collapsing signal count."
    ]
    text_report="\n".join(report)+"\n"
    with open(os.path.join(args.output,"report.md"),"w") as f: f.write(text_report)
    cols=["decision_time_utc","symbol","side","base_score","entry","stop","target","stop_pct","atr_pct","vol_ratio",
          "micro_score","micro_available","micro_pass","book_valid","book_band_pct","book_imbalance_aligned",
          "flow5_aligned","flow15_aligned","oi_change_15m_pct","top_ls_ratio","funding_rate",
          "vwap_aligned_pct","poc_aligned_pct","sweep_reclaim","taker_flow_5m","taker_flow_15m",
          "depth_imbalance","oi_plus_directional_flow","vwap_location","volume_profile_poc","positioning_not_extreme",
          "touch_03_before_sl","target_before_sl","sl_first","post_sl_touch_03","post_sl_target","status",
          "minutes_to_03","minutes_to_target","minutes_to_sl"]
    with open(os.path.join(args.output,"events.csv"),"w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=cols,extrasaction="ignore"); w.writeheader(); w.writerows(baseline)
    with open(os.path.join(args.output,"experimental_events.csv"),"w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=cols,extrasaction="ignore"); w.writeheader(); w.writerows(experimental)
    with open(os.path.join(args.output,"rejected_events.csv"),"w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=cols,extrasaction="ignore"); w.writeheader(); w.writerows(rejected)
    summary={"baseline":bsum,"experimental":esum,"baseline_holdout":bhold,"experimental_holdout":ehold,
             "signals_generated":len(events),"events_with_outcome":len(baseline),
             "experimental_accepted":len(experimental),"experimental_rejected":len(rejected),
             "symbols":symbols_with_events,"test_start_utc":datetime.fromtimestamp(test_start/1000,timezone.utc).isoformat(),
             "data_end_utc":datetime.fromtimestamp(data_end/1000,timezone.utc).isoformat(),
             "holdout_start_utc":datetime.fromtimestamp(holdout_start/1000,timezone.utc).isoformat()}
    with open(os.path.join(args.output,"summary.json"),"w") as f: json.dump(summary,f,indent=2)
    print(text_report,flush=True)


if __name__ == "__main__":
    main()

# Trigger the isolated replay workflow after the workflow file was added.
