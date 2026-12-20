#!/usr/bin/env python3
"""Historical candle replay of the V2.9 USD-M scanner and fixed paper exits.

Uses the original V2.9 technical formulas, 15m/1h/4h context, dynamic
24h discovery ranking, top-250 analysis, top-7 publication, score>=60
paper entries, one entry per symbol, seven concurrent slots, immutable
structural SL/TP, 0.05% slippage and 0.075% fee per side.

Because historical intrabar ticks are unavailable, if SL and a favourable
threshold/TP both fall inside the same 15m candle, SL is conservatively
assumed first.
"""
from __future__ import annotations
import argparse, csv, json, math, os, re, sys, time, urllib.parse, urllib.request, io, zipfile, xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
from numba import njit

BASE = "https://fapi.binance.com"
FALLBACKS = ["https://fapi1.binance.com", "https://fapi2.binance.com"]
INTERVAL_MS = 15 * 60 * 1000
FEE = 0.00075
SLIPPAGE = 0.0005
MAX_POSITIONS = 7
TOP_DISCOVERY = 500
TOP_ANALYSIS = 250
TOP_SIGNALS = 7
ENTRY_SCORE = 60.0
EXCLUDED_ASSETS = {"USDC","FDUSD","TUSD","USDP","DAI","BUSD","USDE","USDS","USTC"}
LEVERAGED_SUFFIX = re.compile(r"(UP|DOWN|BULL|BEAR|[235]L|[235]S)USDT$")

ARCHIVE_BASE = "https://data.binance.vision/data/futures/um/monthly/klines"
S3_BASE = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision/"

def fetch_archive_zip(symbol: str, month: str, attempts: int=4):
    filename=f"{symbol}-15m-{month}.zip"
    url=f"{ARCHIVE_BASE}/{symbol}/15m/{filename}"
    for attempt in range(attempts):
        req=urllib.request.Request(url,headers={"User-Agent":"SPLED-V2.9-USD-M-Historical-Replay/1.0"})
        try:
            with urllib.request.urlopen(req,timeout=40) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if exc.code in (429,500,502,503,504):
                time.sleep(min(20,2**attempt))
                continue
            raise
        except Exception:
            if attempt+1>=attempts:
                raise
            time.sleep(min(20,2**attempt))
    return None

def parse_archive_rows(blob: bytes):
    if not blob:
        return []
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        names=[n for n in archive.namelist() if n.lower().endswith(".csv")]
        if not names:
            return []
        rows=[]
        with archive.open(names[0]) as raw:
            reader=csv.reader(io.TextIOWrapper(raw,encoding="utf-8"))
            for row in reader:
                if not row or row[0].strip().lower() in ("open_time","open time"):
                    continue
                try:
                    if len(row)<8: continue
                    rows.append(tuple(float(row[i]) for i in range(8)))
                except (ValueError,TypeError):
                    continue
        return rows

def list_um_archive_symbols():
    symbols=[]
    params={"list-type":"2","prefix":"data/futures/um/monthly/klines/","delimiter":"/","max-keys":"1000"}
    token=None
    while True:
        p=dict(params)
        if token: p["continuation-token"]=token
        url=S3_BASE+"?"+urllib.parse.urlencode(p)
        req=urllib.request.Request(url,headers={"User-Agent":"SPLED-V2.9-archive-index/1.0"})
        with urllib.request.urlopen(req,timeout=45) as response:
            body=response.read()
        root=ET.fromstring(body)
        ns={"s":"http://s3.amazonaws.com/doc/2006-03-01/"}
        for item in root.findall(".//s:CommonPrefixes/s:Prefix",ns):
            if item.text:
                symbols.append(item.text.rstrip("/").split("/")[-1])
        node=root.find("s:NextContinuationToken",ns)
        token=node.text if node is not None else None
        if not token:
            break
    return sorted(set(symbols))

def month_end_metrics(blob: bytes, last_open: int):
    rows=parse_archive_rows(blob)
    tail=[r for r in rows if int(r[0])<=last_open]
    if len(tail)<97:
        return None
    tail=tail[-97:]
    last_ts=int(tail[-1][0])
    if last_open-last_ts > 4*INTERVAL_MS:
        return None
    old_close=float(tail[0][4])
    last_close=float(tail[-1][4])
    if old_close<=0 or last_close<=0:
        return None
    qvol=sum(float(r[7]) for r in tail[-96:])
    change=(last_close/old_close-1.0)*100.0
    return qvol,change,last_ts

def get_historical_universe(last_open: int, max_symbols: int):
    all_names=list_um_archive_symbols()
    candidates=[]
    for sym in all_names:
        if not sym.endswith("USDT") or "_" in sym or not sym.isascii():
            continue
        base_asset=sym[:-4]
        if base_asset in EXCLUDED_ASSETS or LEVERAGED_SUFFIX.search(sym):
            continue
        candidates.append(sym)
    print(f"ARCHIVE_USDM_SYMBOL_PREFIXES={len(all_names)} USDT_PERP_CANDIDATES={len(candidates)}",flush=True)
    ranked=[]
    nov_cache={}
    done=0
    with ThreadPoolExecutor(max_workers=12) as pool:
        jobs={pool.submit(fetch_archive_zip,sym,"2026-11"):sym for sym in candidates}
        for future in as_completed(jobs):
            sym=jobs[future]
            try:
                blob=future.result()
                if not blob:
                    continue
                metrics=month_end_metrics(blob,last_open)
                if metrics is None:
                    continue
                qvol,change,last_ts=metrics
                if qvol<1_000_000.0:
                    continue
                ranked.append((rank_score(change,qvol),sym,qvol,change))
                nov_cache[sym]=blob
            except Exception as exc:
                print(f"NOV_ARCHIVE_WARNING={sym}:{str(exc)[:100]}",flush=True)
            done+=1
            if done%100==0 or done==len(candidates):
                print(f"UNIVERSE_PROGRESS={done}/{len(candidates)} qualified={len(ranked)}",flush=True)
    ranked.sort(reverse=True)
    ranked=ranked[:max_symbols]
    symbols=[x[1] for x in ranked]
    nov_cache={sym:nov_cache[sym] for sym in symbols}
    return symbols,len(candidates),len(ranked),nov_cache,ranked

def fill_arrays_from_zip(blob, si, fetch_start, n_times, opens, highs, lows, closes, volumes, quotevol):
    if not blob: return 0
    count=0
    rows=parse_archive_rows(blob)
    for row in rows:
        open_time=int(row[0])
        diff=open_time-fetch_start
        if diff<0 or diff%INTERVAL_MS:
            continue
        idx=diff//INTERVAL_MS
        if idx<0 or idx>=n_times:
            continue
        opens[si,idx]=row[1]
        highs[si,idx]=row[2]
        lows[si,idx]=row[3]
        closes[si,idx]=row[4]
        volumes[si,idx]=row[5]
        quotevol[si,idx]=row[7]
        count+=1
    return count

def download_months_for_universe(symbols, months, nov_cache, fetch_start, n_times,
                                 opens, highs, lows, closes, volumes, quotevol):
    total=0
    for si,sym in enumerate(symbols):
        total+=fill_arrays_from_zip(nov_cache.get(sym),si,fetch_start,n_times,
            opens,highs,lows,closes,volumes,quotevol)
    tasks=[(sym,month) for sym in symbols for month in months if month!="2026-11"]
    complete=0
    failures=[]
    symbol_to_idx={sym:i for i,sym in enumerate(symbols)}
    with ThreadPoolExecutor(max_workers=12) as pool:
        jobs={pool.submit(fetch_archive_zip,sym,month):(sym,month) for sym,month in tasks}
        for future in as_completed(jobs):
            sym,month=jobs[future]
            try:
                blob=future.result()
                if blob:
                    si=symbol_to_idx[sym]
                    total+=fill_arrays_from_zip(blob,si,fetch_start,n_times,
                        opens,highs,lows,closes,volumes,quotevol)
            except Exception as exc:
                failures.append((sym,month,str(exc)[:180]))
            complete+=1
            if complete%100==0 or complete==len(tasks):
                print(f"MONTHLY_DATA_PROGRESS={complete}/{len(tasks)} rows_loaded={total} failures={len(failures)}",flush=True)
    return total,failures

def rank_score(change_pct: float, quote_volume: float) -> float:
    return abs(change_pct) * 0.70 + math.log1p(max(0.0, quote_volume)) * 0.30

def ema_py(values, period):
    """Exact Kotlin V2.9 EMA helper: SMA seed then standard recursive EMA."""
    if len(values) < period:
        return 0.0
    k = 2.0 / (period + 1.0)
    e = float(np.mean(values[:period]))
    for x in values[period:]:
        e = float(x) * k + e * (1.0-k)
    return e

@njit
def _ema(a, period):
    n = len(a)
    if n < period:
        return 0.0
    sm = 0.0
    for i in range(period):
        sm += a[i]
    e = sm / period
    k = 2.0 / (period + 1.0)
    for i in range(period, n):
        e = a[i] * k + e * (1.0-k)
    return e

@njit
def _rsi_at(a, end, period=14):
    gain = 0.0
    loss = 0.0
    for i in range(end-period+1, end+1):
        d = a[i] - a[i-1]
        if d > 0.0:
            gain += d
        else:
            loss -= d
    if loss == 0.0:
        return 100.0
    rs = (gain/period)/(loss/period)
    return 100.0 - 100.0/(1.0+rs)

@njit
def _macd_values_and_signal(c):
    # Match V2.9: EMA12 - EMA26 for each prefix length 26..N, then EMA9.
    e12 = 0.0
    for i in range(12):
        e12 += c[i]
    e12 /= 12.0
    k12 = 2.0/13.0
    for i in range(12, 26):
        e12 = c[i]*k12 + e12*(1.0-k12)
    e26 = 0.0
    for i in range(26):
        e26 += c[i]
    e26 /= 26.0
    macd = np.empty(len(c)-25, dtype=np.float64)
    macd[0] = e12-e26
    k26 = 2.0/27.0
    pos = 1
    for i in range(26, len(c)):
        e12 = c[i]*k12 + e12*(1.0-k12)
        e26 = c[i]*k26 + e26*(1.0-k26)
        macd[pos] = e12-e26
        pos += 1
    signal = _ema(macd, 9)
    return e12-e26, signal

@njit
def _make_htf(closes, sym, t, block, size):
    out = np.empty(size, dtype=np.float64)
    current_bucket = t // block
    for j in range(size):
        bucket = current_bucket - size + 1 + j
        if bucket < 0:
            return out[:0]
        idx = min(t, bucket*block + block - 1)
        out[j] = closes[sym, idx]
        if not np.isfinite(out[j]):
            return out[:0]
    return out

@njit
def _signal_for_symbol(sym, t, change_pct, btc_trend,
                       opens, highs, lows, closes, volumes):
    # Match V2.9 buildSignal using the last 120 15m bars.
    if t < 119:
        return 0, 0.0, 0.0, 0.0, 0.0
    c15 = np.empty(120, dtype=np.float64)
    v15 = np.empty(120, dtype=np.float64)
    h15 = np.empty(120, dtype=np.float64)
    l15 = np.empty(120, dtype=np.float64)
    start = t-119
    for j in range(120):
        ix = start+j
        c15[j] = closes[sym,ix]
        v15[j] = volumes[sym,ix]
        h15[j] = highs[sym,ix]
        l15[j] = lows[sym,ix]
        if (not np.isfinite(c15[j]) or not np.isfinite(v15[j])
            or not np.isfinite(h15[j]) or not np.isfinite(l15[j])):
            return 0, 0.0, 0.0, 0.0, 0.0

    c1h = _make_htf(closes, sym, t, 4, 50)
    c4h = _make_htf(closes, sym, t, 16, 50)
    if len(c1h) < 30 or len(c4h) < 30:
        return 0, 0.0, 0.0, 0.0, 0.0

    fast = _ema(c15[60:],9)
    slow = _ema(c15[60:],21)
    hfast = _ema(c1h,9)
    hslow = _ema(c1h,21)
    ffast = _ema(c4h,9)
    fslow = _ema(c4h,21)
    r = _rsi_at(c15,119,14)
    macd_line, macd_signal = _macd_values_and_signal(c15)
    macd_bull = macd_line > macd_signal
    macd_bear = macd_line < macd_signal

    recent_rsi = 0.0
    previous_rsi = 0.0
    for j in range(100,120):
        recent_rsi += _rsi_at(c15,j,14)
    recent_rsi /= 20.0
    for j in range(80,100):
        previous_rsi += _rsi_at(c15,j,14)
    previous_rsi /= 20.0
    cur_min = c15[100]
    prev_min = c15[80]
    cur_max = c15[100]
    prev_max = c15[80]
    for j in range(101,120):
        cur_min = min(cur_min,c15[j])
        cur_max = max(cur_max,c15[j])
    for j in range(81,100):
        prev_min = min(prev_min,c15[j])
        prev_max = max(prev_max,c15[j])
    bullish_div = cur_min < prev_min and recent_rsi > previous_rsi
    bearish_div = cur_max > prev_max and recent_rsi < previous_rsi

    atr = 0.0
    for j in range(106,120):
        tr = max(h15[j]-l15[j], abs(h15[j]-c15[j-1]), abs(l15[j]-c15[j-1]))
        atr += tr
    atr /= 14.0
    last = c15[119]
    if last <= 0.0 or fast <= 0.0 or slow <= 0.0:
        return 0, 0.0, 0.0, 0.0, 0.0
    atr_pct = atr/last*100.0
    avg_vol = 0.0
    for j in range(99,119):
        avg_vol += v15[j]
    avg_vol = max(avg_vol/20.0,1e-10)
    vol_ratio = v15[119]/avg_vol
    if vol_ratio < 0.65 or atr_pct < 0.10 or atr_pct > 4.5:
        return 0, 0.0, 0.0, 0.0, 0.0

    long_votes = 0
    if fast > slow: long_votes += 1
    if hfast > hslow: long_votes += 1
    if ffast > fslow: long_votes += 1
    if macd_bull: long_votes += 1
    if (48.0 <= r <= 72.0) or bullish_div: long_votes += 1
    if change_pct > -4.0: long_votes += 1
    short_votes = 0
    if fast < slow: short_votes += 1
    if hfast < hslow: short_votes += 1
    if ffast < fslow: short_votes += 1
    if macd_bear: short_votes += 1
    if (28.0 <= r <= 52.0) or bearish_div: short_votes += 1
    if change_pct < 4.0: short_votes += 1

    side = 0
    votes = 0
    if long_votes >= 4 and long_votes >= short_votes+2:
        side = 1
        votes = long_votes
    elif short_votes >= 4 and short_votes >= long_votes+2:
        side = -1
        votes = short_votes
    else:
        return 0, 0.0, 0.0, 0.0, 0.0

    technical_score = 48.0 + votes*6.0
    technical_score += min(8.0,max(0.0,(vol_ratio-0.8)*8.0))
    technical_score += min(5.0,max(0.0,(atr_pct-0.25)*2.0))
    # The base V2.9 app has no MlModel.load() call: model remains null,
    # so the original technical-only fallback has zero ML adjustment.
    score = min(99.0,max(0.0,technical_score))
    if score < 55.0:
        return 0, 0.0, 0.0, 0.0, 0.0

    # Confirmed 15m pivots in bars 78..118; pivot is only known at current bar close.
    last_pivot_low = np.nan
    last_pivot_high = np.nan
    nearest_high = np.inf
    nearest_low = -np.inf
    for j in range(78,119):
        if h15[j] >= h15[j-1] and h15[j] > h15[j+1]:
            if h15[j] > last:
                nearest_high = min(nearest_high,h15[j])
            if h15[j] > last:
                last_pivot_high = h15[j]
        if l15[j] <= l15[j-1] and l15[j] < l15[j+1]:
            if l15[j] < last:
                last_pivot_low = l15[j]
            if l15[j] < last:
                nearest_low = max(nearest_low,l15[j])
    buffer = atr*0.12
    stop = 0.0
    target = 0.0
    if side == 1:
        if np.isfinite(last_pivot_low):
            stop = last_pivot_low-buffer
        else:
            recent_low = l15[107]
            for j in range(108,120):
                recent_low = min(recent_low,l15[j])
            stop = recent_low-buffer
        if np.isfinite(nearest_high):
            target = nearest_high
        else:
            target = last+max(atr,abs(last-stop)*1.30)
    else:
        if np.isfinite(last_pivot_high):
            stop = last_pivot_high+buffer
        else:
            recent_high = h15[107]
            for j in range(108,120):
                recent_high = max(recent_high,h15[j])
            stop = recent_high+buffer
        if np.isfinite(nearest_low):
            target = nearest_low
        else:
            target = last-max(atr,abs(stop-last)*1.30)

    if (not np.isfinite(stop) or not np.isfinite(target)
        or stop <= 0.0 or target <= 0.0):
        return 0, 0.0, 0.0, 0.0, 0.0
    if (side == 1 and (stop >= last or target <= last)) or (side == -1 and (stop <= last or target >= last)):
        return 0, 0.0, 0.0, 0.0, 0.0
    if (btc_trend == 1 and side == -1) or (btc_trend == -1 and side == 1):
        score = max(0.0,score-7.0)
    return side, score, last, stop, target

@njit
def _scan_candidates(candidates, t, changes, btc_trend,
                     opens, highs, lows, closes, volumes):
    m=len(candidates)
    sides=np.zeros(m,dtype=np.int8)
    scores=np.zeros(m,dtype=np.float64)
    entries=np.zeros(m,dtype=np.float64)
    stops=np.zeros(m,dtype=np.float64)
    targets=np.zeros(m,dtype=np.float64)
    for j in range(m):
        si=int(candidates[j])
        side,score,entry,stop,target=_signal_for_symbol(
            si,t,changes[si],btc_trend,opens,highs,lows,closes,volumes)
        sides[j]=side
        scores[j]=score
        entries[j]=entry
        stops[j]=stop
        targets[j]=target
    return sides,scores,entries,stops,targets

def build_1h_closes(close_matrix, sym, t, block, count):
    current_bucket = t // block
    out = []
    for j in range(count):
        bucket = current_bucket-count+1+j
        ix = min(t, bucket*block+block-1)
        if bucket < 0 or ix < 0:
            return None
        val = close_matrix[sym,ix]
        if not np.isfinite(val):
            return None
        out.append(float(val))
    return np.asarray(out,dtype=np.float64)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--days",type=int,default=90)
    ap.add_argument("--warmup-days",type=int,default=14)
    ap.add_argument("--max-symbols",type=int,default=500)
    ap.add_argument("--horizon-minutes",type=int,default=60)
    ap.add_argument("--scan-every-bars",type=int,default=1)
    ap.add_argument("--out",default="backtest-results")
    args=ap.parse_args()
    outdir=Path(args.out)
    outdir.mkdir(parents=True,exist_ok=True)

    # Latest complete 90-day calendar window in the Binance monthly archive.
    # Sep 1 00:00 through Nov 30 00:00 UTC = exactly 90 days; last candle opens Nov 29 23:45.
    from datetime import datetime, timedelta
    test_end_dt=datetime(2026,11,30,0,0,tzinfo=timezone.utc)
    test_start_dt=test_end_dt-timedelta(days=args.days)
    eval_start_open=int(test_start_dt.timestamp()*1000)
    test_end_exclusive=int(test_end_dt.timestamp()*1000)
    last_open=test_end_exclusive-INTERVAL_MS
    warmup_bars=args.warmup_days*96
    fetch_start=eval_start_open-warmup_bars*INTERVAL_MS
    n_times=(last_open-fetch_start)//INTERVAL_MS+1
    first_eval=(eval_start_open-fetch_start)//INTERVAL_MS
    print(f"TEST_WINDOW_UTC={datetime.fromtimestamp(eval_start_open/1000,tz=timezone.utc).isoformat()} to {test_end_dt.isoformat()}",flush=True)
    print(f"DATA_START_UTC={datetime.fromtimestamp(fetch_start/1000,tz=timezone.utc).isoformat()} bars={n_times}",flush=True)

    symbols,eligible_count,ranked_count,nov_cache,ranked=get_historical_universe(last_open,args.max_symbols)
    print(f"ARCHIVE_ACTIVE_LIQUID_UNIVERSE={ranked_count} SYMBOLS_SELECTED={len(symbols)}",flush=True)
    if "BTCUSDT" not in symbols:
        raise RuntimeError("BTCUSDT is absent from the historical Nov 2026 liquid USD-M archive universe.")
    n=len(symbols)
    opens=np.full((n,n_times),np.nan,dtype=np.float64)
    highs=np.full((n,n_times),np.nan,dtype=np.float64)
    lows=np.full((n,n_times),np.nan,dtype=np.float64)
    closes=np.full((n,n_times),np.nan,dtype=np.float64)
    volumes=np.full((n,n_times),np.nan,dtype=np.float32)
    quotevol=np.full((n,n_times),np.nan,dtype=np.float64)

    month_list=[]
    cursor=datetime.fromtimestamp(fetch_start/1000,tz=timezone.utc).replace(day=1)
    last_month=datetime.fromtimestamp(last_open/1000,tz=timezone.utc).replace(day=1)
    while cursor<=last_month:
        month_list.append(cursor.strftime("%Y-%m"))
        if cursor.month==12:
            cursor=cursor.replace(year=cursor.year+1,month=1)
        else:
            cursor=cursor.replace(month=cursor.month+1)
    rows_loaded,failures=download_months_for_universe(
        symbols,month_list,nov_cache,fetch_start,n_times,
        opens,highs,lows,closes,volumes,quotevol)
    print(f"HISTORICAL_CANDLES_LOADED={rows_loaded} MONTHS={month_list} FILE_ERRORS={len(failures)}",flush=True)
    if failures:
        (outdir/"data_failures.json").write_text(json.dumps(failures,indent=2))
    if rows_loaded==0:
        raise RuntimeError("No historical USD-M candles could be loaded from the official archive.")
    # Precompute cumulative 15m quote-volume for original 96-bar rolling liquidity gate.
    q_safe=np.nan_to_num(quotevol,nan=0.0)
    q_cum=np.cumsum(q_safe,axis=1,dtype=np.float64)
    symbol_index={s:i for i,s in enumerate(symbols)}
    btc_idx=symbol_index["BTCUSDT"]
    # Compact per-entry state.
    positions=[]
    trades=[]
    trade_id=0
    eval_count=0
    for t in range(first_eval, n_times, args.scan_every_bars):
        # First process open positions against the current 15m OHLC bar.
        survivors=[]
        for p in positions:
            si=p["si"]
            o=opens[si,t]; hi=highs[si,t]; lo=lows[si,t]
            if not (np.isfinite(o) and np.isfinite(hi) and np.isfinite(lo)):
                survivors.append(p); continue
            if p["side"]==1:
                stop_touch=(o<=p["stop"] or lo<=p["stop"])
                target_touch=(o>=p["target"] or hi>=p["target"])
                favourable_touch=(o>=p["threshold"] or hi>=p["threshold"])
            else:
                stop_touch=(o>=p["stop"] or hi>=p["stop"])
                target_touch=(o<=p["target"] or lo<=p["target"])
                favourable_touch=(o<=p["threshold"] or lo<=p["threshold"])
            # Stop wins ties on the same OHLC bar; do not count a same-bar +0.3% touch.
            if stop_touch:
                p["exit"]="SL"
                p["exit_index"]=t
                p["exit_price"]=p["stop"]
                trades.append(p)
                continue
            if favourable_touch and not p["hit03"]:
                p["hit03"]=True
                p["hit03_index"]=t
            if target_touch:
                p["exit"]="TP"
                p["exit_index"]=t
                p["exit_price"]=p["target"]
                trades.append(p)
                continue
            survivors.append(p)
        positions=survivors

        # Reconstruct historical 24h ticker movement and quote-volume ranking.
        prev=t-96
        if prev<0:
            continue
        current=closes[:,t]
        old=closes[:,prev]
        valid=np.isfinite(current)&np.isfinite(old)&(old>0)
        change_pct=np.zeros(n,dtype=np.float64)
        change_pct[valid]=(current[valid]/old[valid]-1.0)*100.0
        qsum=q_cum[:,t]-(q_cum[:,prev] if prev>0 else 0.0)
        valid &= qsum>=1_000_000.0
        valid_idx=np.flatnonzero(valid)
        if len(valid_idx)==0:
            continue
        rank_values=np.abs(change_pct[valid_idx])*0.70+np.log1p(np.maximum(qsum[valid_idx],0.0))*0.30
        order=np.argsort(rank_values)[::-1]
        ranked_idx=valid_idx[order[:TOP_DISCOVERY]]
        deep_idx=ranked_idx[:TOP_ANALYSIS]
        if len(deep_idx)==0:
            continue

        # BTC 1h regime; latest 1h bar is partial, just as Binance REST returns during a live hour.
        btc_1h=build_1h_closes(closes,btc_idx,t,4,80)
        btc_trend=0
        if btc_1h is not None:
            e9=ema_py(btc_1h,9)
            e21=ema_py(btc_1h,21)
            if e9>e21*1.001: btc_trend=1
            elif e9<e21*0.999: btc_trend=-1

        # Compile the same deterministic scanner calculation over the ranked 250.
        candidates=np.asarray(deep_idx,dtype=np.int64)
        ss,scores,entries,stops,targets=_scan_candidates(
            candidates,t,change_pct,btc_trend,opens,highs,lows,closes,volumes)
        sig_idx=np.flatnonzero(ss!=0)
        if len(sig_idx):
            top_order=sig_idx[np.argsort(scores[sig_idx])[::-1][:TOP_SIGNALS]]
            # PaperEngine.enter: only published top-7, score>=60, unique open symbol, max 7.
            for j in top_order:
                if len(positions)>=MAX_POSITIONS:
                    break
                if scores[j]<ENTRY_SCORE:
                    continue
                si=int(candidates[j])
                if any(p["si"]==si for p in positions):
                    continue
                side=int(ss[j])
                raw_entry=float(entries[j])
                entry=raw_entry*(1.0+SLIPPAGE if side==1 else 1.0-SLIPPAGE)
                stop=float(stops[j]); target=float(targets[j])
                threshold=entry*(1.003 if side==1 else 1.0/1.003)
                trade_id+=1
                positions.append({
                    "trade_id":trade_id,"symbol":symbols[si],"si":si,
                    "side":side,"side_text":"LONG" if side==1 else "SHORT",
                    "score":float(scores[j]),"signal_entry":raw_entry,"entry":entry,
                    "stop":stop,"target":target,"threshold":threshold,
                    "opened_index":t,"opened_ms":fetch_start+t*INTERVAL_MS,
                    "hit03":False,"hit03_index":-1,"exit":"OPEN",
                    "exit_index":-1,"exit_price":np.nan,
                    "hit03_60":False,"target_60":False,"sl_60":False,
                })
        eval_count+=1
        if eval_count%480==0:
            print(f"REPLAY_PROGRESS={eval_count} scan snapshots | entries={trade_id} closed={len(trades)} open={len(positions)}",flush=True)

    # Include the still-open positions as censored observations; their thresholds may or may not have been touched.
    all_trades=trades+positions
    total_entries=len(all_trades)
    resolved=len(trades)
    tp_count=sum(1 for p in trades if p["exit"]=="TP")
    sl_count=sum(1 for p in trades if p["exit"]=="SL")
    touch03_count=sum(1 for p in all_trades if p["hit03"])
    open_count=len(positions)
    # 60m results: denominator only for entries with four complete future 15m candles.
    horizon_bars=max(1,int(math.ceil(args.horizon_minutes/15.0)))
    eligible_horizon=0
    for p in all_trades:
        if p["opened_index"]+horizon_bars>=n_times:
            continue
        eligible_horizon+=1
        opened=p["opened_index"]
        for k in range(opened+1,min(n_times,opened+horizon_bars+1)):
            si=p["si"]
            o=opens[si,k]; hi=highs[si,k]; lo=lows[si,k]
            if not (np.isfinite(o) and np.isfinite(hi) and np.isfinite(lo)):
                continue
            if p["side"]==1:
                st=(o<=p["stop"] or lo<=p["stop"])
                tp=(o>=p["target"] or hi>=p["target"])
                f03=(o>=p["threshold"] or hi>=p["threshold"])
            else:
                st=(o>=p["stop"] or hi>=p["stop"])
                tp=(o<=p["target"] or lo<=p["target"])
                f03=(o<=p["threshold"] or lo<=p["threshold"])
            if st:
                p["sl_60"]=True
                break
            if f03: p["hit03_60"]=True
            if tp:
                p["target_60"]=True
                break

    # For the completed population, the same-bar stop-first rule applies; include still-open
    # trades as censored and report their count separately instead of pretending they lost.
    hit03_resolved=sum(1 for p in trades if p["hit03"])
    summary={
        "engine":"SPLED V2.9 original technical scanner + USD-M Futures + single immutable entry/SL/TP",
        "test_start_utc":datetime.fromtimestamp(eval_start_open/1000,tz=timezone.utc).isoformat(),
        "test_end_utc":datetime.fromtimestamp((last_open+INTERVAL_MS)/1000,tz=timezone.utc).isoformat(),
        "data_source":"Binance official USD-M monthly kline archive (futures/um/monthly/klines), Sep-Nov 2026; 14-day warm-up from Aug 18.",
        "universe_method":"USD-M archive-listed USDT symbols with Nov 29 2026 rolling-24h quote volume >= 1,000,000; ranked by original V2.9 discovery formula; max 500.",
        "historical_archive_candidate_count":eligible_count,
        "monthly_archive_files_requested":len(symbols)*len(month_list),
        "historical_candles_loaded":rows_loaded,
        "warmup_days":args.warmup_days,"test_days":args.days,
        "universe_eligible_current":eligible_count,"current_liquid_ranked":ranked_count,
        "symbols_downloaded":len(symbols),"symbols_download_failed":len(failures),
        "analysis_per_snapshot":TOP_ANALYSIS,"published_per_snapshot":TOP_SIGNALS,
        "paper_max_concurrent":MAX_POSITIONS,"paper_entry_score_min":ENTRY_SCORE,
        "scan_every_minutes":args.scan_every_bars*15,
        "fee_per_side_pct":FEE*100,"slippage_per_side_pct":SLIPPAGE*100,
        "entries":total_entries,"closed_by_sl_or_tp":resolved,"take_profit_hits":tp_count,
        "stop_loss_hits":sl_count,"open_at_test_end_censored":open_count,
        "touch_0_3_before_sl_all_entries":touch03_count,
        "touch_0_3_pct_all_entries":(touch03_count/total_entries*100 if total_entries else 0.0),
        "touch_0_3_before_sl_closed_only":hit03_resolved,
        "touch_0_3_pct_closed_only":(hit03_resolved/resolved*100 if resolved else 0.0),
        "target_hit_before_sl_all_entries":tp_count,
        "target_hit_pct_all_entries":(tp_count/total_entries*100 if total_entries else 0.0),
        "target_hit_pct_closed_only":(tp_count/resolved*100 if resolved else 0.0),
        "sl_first_pct_closed_only":(sl_count/resolved*100 if resolved else 0.0),
        "horizon_minutes":args.horizon_minutes,
        "horizon_eligible_entries":eligible_horizon,
        "touch_0_3_within_horizon":sum(1 for p in all_trades if p["hit03_60"]),
        "touch_0_3_pct_within_horizon":(sum(1 for p in all_trades if p["hit03_60"])/eligible_horizon*100 if eligible_horizon else 0.0),
        "target_hit_within_horizon":sum(1 for p in all_trades if p["target_60"]),
        "target_hit_pct_within_horizon":(sum(1 for p in all_trades if p["target_60"])/eligible_horizon*100 if eligible_horizon else 0.0),
        "sl_first_within_horizon":sum(1 for p in all_trades if p["sl_60"]),
        "open_or_no_exit_by_test_end":open_count,
        "caution":"Archive-derived November USD-M universe creates survivorship bias and may not include contracts delisted before Nov 2026. Historical 15m OHLC replay cannot resolve exact intrabar path; same-bar SL takes precedence. App scans more frequently than this 15m close replay. Open trades are censored and shown separately.",
    }
    (outdir/"summary.json").write_text(json.dumps(summary,indent=2))
    fields=["trade_id","symbol","side_text","score","signal_entry","entry","stop","target",
        "opened_utc","exit","exit_price","exit_utc","hit_0_3_before_sl","hit_0_3_within_horizon","target_within_horizon"]
    with (outdir/"trades.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
        for p in all_trades:
            def iso(ix):
                return "" if ix is None or ix<0 else datetime.fromtimestamp((fetch_start+ix*INTERVAL_MS)/1000,tz=timezone.utc).isoformat()
            w.writerow({
                "trade_id":p["trade_id"],"symbol":p["symbol"],"side_text":p["side_text"],
                "score":round(p["score"],4),"signal_entry":p["signal_entry"],"entry":p["entry"],
                "stop":p["stop"],"target":p["target"],"opened_utc":iso(p["opened_index"]),
                "exit":p["exit"],"exit_price":p["exit_price"] if np.isfinite(p["exit_price"]) else "",
                "exit_utc":iso(p["exit_index"]),"hit_0_3_before_sl":p["hit03"],
                "hit_0_3_within_horizon":p["hit03_60"],"target_within_horizon":p["target_60"]
            })
    print("BACKTEST_SUMMARY_JSON="+json.dumps(summary,sort_keys=True),flush=True)
    print(f"RESULT_0_3_BEFORE_SL={touch03_count}/{total_entries} ({summary['touch_0_3_pct_all_entries']:.2f}%)",flush=True)
    print(f"RESULT_TARGET_HIT={tp_count}/{total_entries} ({summary['target_hit_pct_all_entries']:.2f}%)",flush=True)
    print(f"RESULT_CLOSED_TP={tp_count} SL={sl_count} OPEN_CENSORED={open_count}",flush=True)
    print(f"RESULT_{args.horizon_minutes}M_0_3={summary['touch_0_3_within_horizon']}/{eligible_horizon} ({summary['touch_0_3_pct_within_horizon']:.2f}%)",flush=True)
    print(f"RESULT_{args.horizon_minutes}M_TARGET={summary['target_hit_within_horizon']}/{eligible_horizon} ({summary['target_hit_pct_within_horizon']:.2f}%)",flush=True)

if __name__=="__main__":
    main()

# Historical replay script schema: V2.9_USDM_FIXED_EXITS_REPLAY_V1
