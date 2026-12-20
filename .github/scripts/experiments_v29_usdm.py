#!/usr/bin/env python3
"""Controlled entry/SL/TP experiments using original V2.9 USD-M signal rules.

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
    # Do not choose symbols using end-of-window (November) liquidity.
    # Load every archived USD-M symbol; reconstruct liquid candidates at each
    # historical timestamp using only the rolling 24h data available then.
    all_names=list_um_archive_symbols()
    candidates=[]
    for sym in all_names:
        if not sym.endswith("USDT") or "_" in sym or not sym.isascii():
            continue
        base_asset=sym[:-4]
        if base_asset in EXCLUDED_ASSETS or LEVERAGED_SUFFIX.search(sym):
            continue
        candidates.append(sym)
    candidates=sorted(set(candidates))
    if max_symbols > 0:
        candidates=candidates[:max_symbols]
    print(
        f"ARCHIVE_SYMBOL_PREFIXES={len(all_names)} "
        f"POINT_IN_TIME_CANDIDATES={len(candidates)} MAX_SYMBOLS={max_symbols}",
        flush=True
    )
    # Symbols listed after the test window have no candles at earlier timestamps,
    # so historical NaN/data checks naturally exclude them.
    ranked=[(0.0,sym,0.0,0.0) for sym in candidates]
    return candidates,len(all_names),len(candidates),{},ranked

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
    # Download every symbol/month; no month-end-only universe cache is used.
    total=0
    tasks=[(sym,month) for sym in symbols for month in months]
    complete=0
    failures=[]
    symbol_to_idx={sym:i for i,sym in enumerate(symbols)}
    with ThreadPoolExecutor(max_workers=16) as pool:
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
            if complete%250==0 or complete==len(tasks):
                print(
                    f"MONTHLY_DATA_PROGRESS={complete}/{len(tasks)} "
                    f"rows_loaded={total} failures={len(failures)}",
                    flush=True
                )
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
    # Exclude the current, still-forming higher-timeframe bucket.
    last_completed_bucket = t // block - 1
    for j in range(size):
        bucket = last_completed_bucket - size + 1 + j
        if bucket < 0:
            return out[:0]
        idx = bucket*block + block - 1
        if idx > t:
            return out[:0]
        out[j] = closes[sym, idx]
        if not np.isfinite(out[j]):
            return out[:0]
    return out

@njit
def _signal_for_symbol(sym, t, change_pct, btc_trend,
                       opens, highs, lows, closes, volumes):
    # Match V2.9 buildSignal using the last 120 15m bars.
    if t < 119:
        return 0, 0.0, 0.0, 0.0, 0.0, 0.0, np.nan, np.nan, 0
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
            return 0, 0.0, 0.0, 0.0, 0.0, 0.0, np.nan, np.nan, 0

    c1h = _make_htf(closes, sym, t, 4, 50)
    c4h = _make_htf(closes, sym, t, 16, 50)
    if len(c1h) < 30 or len(c4h) < 30:
        return 0, 0.0, 0.0, 0.0, 0.0, 0.0, np.nan, np.nan, 0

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
        return 0, 0.0, 0.0, 0.0, 0.0, 0.0, np.nan, np.nan, 0
    atr_pct = atr/last*100.0
    avg_vol = 0.0
    for j in range(99,119):
        avg_vol += v15[j]
    avg_vol = max(avg_vol/20.0,1e-10)
    vol_ratio = v15[119]/avg_vol
    if vol_ratio < 0.65 or atr_pct < 0.10 or atr_pct > 4.5:
        return 0, 0.0, 0.0, 0.0, 0.0, 0.0, np.nan, np.nan, 0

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
        return 0, 0.0, 0.0, 0.0, 0.0, 0.0, np.nan, np.nan, 0

    technical_score = 48.0 + votes*6.0
    technical_score += min(8.0,max(0.0,(vol_ratio-0.8)*8.0))
    technical_score += min(5.0,max(0.0,(atr_pct-0.25)*2.0))
    # The base V2.9 app has no MlModel.load() call: model remains null,
    # so the original technical-only fallback has zero ML adjustment.
    score = min(99.0,max(0.0,technical_score))
    if score < 55.0:
        return 0, 0.0, 0.0, 0.0, 0.0, 0.0, np.nan, np.nan, 0

    # Confirmed 15m pivots in bars 78..118; pivot is only known at current bar close.
    last_pivot_low = np.nan
    last_pivot_high = np.nan
    nearest_high = np.inf
    nearest_low = -np.inf
    nearest_support = -np.inf
    nearest_resistance = np.inf
    for j in range(78,119):
        if h15[j] >= h15[j-1] and h15[j] > h15[j+1]:
            if h15[j] > last:
                nearest_high = min(nearest_high,h15[j])
                nearest_resistance = min(nearest_resistance,h15[j])
                last_pivot_high = h15[j]
        if l15[j] <= l15[j-1] and l15[j] < l15[j+1]:
            if l15[j] < last:
                last_pivot_low = l15[j]
                nearest_support = max(nearest_support,l15[j])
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
        return 0, 0.0, 0.0, 0.0, 0.0, 0.0, np.nan, np.nan, 0
    if (side == 1 and (stop >= last or target <= last)) or (side == -1 and (stop <= last or target >= last)):
        return 0, 0.0, 0.0, 0.0, 0.0, 0.0, np.nan, np.nan, 0
    if (btc_trend == 1 and side == -1) or (btc_trend == -1 and side == 1):
        score = max(0.0,score-7.0)
    support = nearest_support if np.isfinite(nearest_support) else np.nan
    resistance = nearest_resistance if np.isfinite(nearest_resistance) else np.nan
    return side, score, last, stop, target, atr, support, resistance, votes

@njit
def _scan_candidates(candidates, t, changes, btc_trend,
                     opens, highs, lows, closes, volumes):
    m=len(candidates)
    sides=np.zeros(m,dtype=np.int8)
    scores=np.zeros(m,dtype=np.float64)
    entries=np.zeros(m,dtype=np.float64)
    stops=np.zeros(m,dtype=np.float64)
    targets=np.zeros(m,dtype=np.float64)
    atrs=np.zeros(m,dtype=np.float64)
    supports=np.full(m,np.nan,dtype=np.float64)
    resistances=np.full(m,np.nan,dtype=np.float64)
    votes_out=np.zeros(m,dtype=np.int8)
    for j in range(m):
        si=int(candidates[j])
        side,score,entry,stop,target,atr,support,resistance,votes=_signal_for_symbol(
            si,t,changes[si],btc_trend,opens,highs,lows,closes,volumes)
        sides[j]=side
        scores[j]=score
        entries[j]=entry
        stops[j]=stop
        targets[j]=target
        atrs[j]=atr
        supports[j]=support
        resistances[j]=resistance
        votes_out[j]=votes
    return sides,scores,entries,stops,targets,atrs,supports,resistances,votes_out

def build_1h_closes(close_matrix, sym, t, block, count):
    # BTC context also uses fully completed 1h candles only.
    last_completed_bucket = t // block - 1
    out = []
    for j in range(count):
        bucket = last_completed_bucket-count+1+j
        ix = bucket*block+block-1
        if bucket < 0 or ix < 0 or ix > t:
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
    ap.add_argument("--max-symbols",type=int,default=0)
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
    print(f"POINT_IN_TIME_ARCHIVE_CANDIDATE_UNIVERSE={ranked_count} SYMBOLS_LOADED={len(symbols)}",flush=True)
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
    # Parallel controlled experiments. Each variant sees the same signal snapshots,
    # same top-250 universe, same top-7 ranking convention, same fees and slippage.
    variants = {
        "baseline_original": {
            "entry":"close","stop":"latest_pivot","min_rr":0.0,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"min_votes":4,"trail03":False,
        },
        "votes_only_ranking": {
            "entry":"close","stop":"latest_pivot","min_rr":0.0,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"min_votes":4,"trail03":False,"score_mode":"votes_only",
        },
        "target_min_0.30pct": {
            "entry":"close","stop":"latest_pivot","min_rr":0.0,"min_reward_pct":0.30,
            "max_stop_atr":1e9,"min_votes":4,"trail03":False,
        },
        "min_rr_1.20": {
            "entry":"close","stop":"latest_pivot","min_rr":1.20,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"min_votes":4,"trail03":False,
        },
        "max_stop_2.5ATR": {
            "entry":"close","stop":"latest_pivot","min_rr":0.0,"min_reward_pct":0.0,
            "max_stop_atr":2.5,"min_votes":4,"trail03":False,
        },
        "votes_5_of_6": {
            "entry":"close","stop":"latest_pivot","min_rr":0.0,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"min_votes":5,"trail03":False,
        },
        "quality_combo": {
            "entry":"close","stop":"latest_pivot","min_rr":1.20,"min_reward_pct":0.30,
            "max_stop_atr":2.5,"min_votes":5,"trail03":False,
        },
        "quality_combo_lock_0.3": {
            "entry":"close","stop":"latest_pivot","min_rr":1.20,"min_reward_pct":0.30,
            "max_stop_atr":2.5,"min_votes":5,"trail03":True,
        },
        "nearest_pivot_stop_combo": {
            "entry":"close","stop":"nearest_pivot","min_rr":1.20,"min_reward_pct":0.30,
            "max_stop_atr":2.5,"min_votes":5,"trail03":False,
        },
        "pullback_0.15ATR_combo": {
            "entry":"pullback","pullback_atr":0.15,"expiry_bars":4,
            "stop":"latest_pivot","min_rr":1.20,"min_reward_pct":0.30,
            "max_stop_atr":2.5,"min_votes":5,"trail03":False,
        },
        "nextbar_confirm_combo": {
            "entry":"confirm","expiry_bars":1,
            "stop":"latest_pivot","min_rr":1.20,"min_reward_pct":0.30,
            "max_stop_atr":2.5,"min_votes":5,"trail03":False,
        },
        "baseline_lock_0.3": {
            "entry":"close","stop":"latest_pivot","min_rr":0.0,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":True,
        },
        "min_rr_1.0": {
            "entry":"close","stop":"latest_pivot","min_rr":1.0,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":False,
        },
        "min_rr_1.5": {
            "entry":"close","stop":"latest_pivot","min_rr":1.5,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":False,
        },
        "min_rr_2.0": {
            "entry":"close","stop":"latest_pivot","min_rr":2.0,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":False,
        },
        "min_rr_1.2_lock_0.3": {
            "entry":"close","stop":"latest_pivot","min_rr":1.20,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":True,
        },
        "min_rr_1.2_maxrisk_1.2pct": {
            "entry":"close","stop":"latest_pivot","min_rr":1.20,"min_reward_pct":0.30,
            "max_stop_atr":1e9,"max_stop_pct":1.2,"min_votes":4,"trail03":False,
        },
        "baseline_maxrisk_1.2pct": {
            "entry":"close","stop":"latest_pivot","min_rr":0.0,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1.2,"min_votes":4,"trail03":False,
        },
        "min_rr_1.2_ATRstop_1.5": {
            "entry":"close","stop":"atr_1.5","min_rr":1.20,"min_reward_pct":0.30,
            "max_stop_atr":1e9,"max_stop_pct":1.2,"min_votes":4,"trail03":False,
        },
        "pullback_0.15ATR_only": {
            "entry":"pullback","pullback_atr":0.15,"expiry_bars":4,
            "stop":"latest_pivot","min_rr":0.0,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":False,
        },
        "nextbar_confirm_only": {
            "entry":"confirm","expiry_bars":1,
            "stop":"latest_pivot","min_rr":0.0,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":False,
        },
        "rr12_lock27": {
            "entry":"close","stop":"latest_pivot","min_rr":1.20,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":True,
            "lock_trigger_pct":0.30,"lock_stop_pct":0.27,
        },
        "rr12_lock27_cd4": {
            "entry":"close","stop":"latest_pivot","min_rr":1.20,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":True,
            "lock_trigger_pct":0.30,"lock_stop_pct":0.27,"cooldown_bars":4,
        },
        "rr12_lock32_cd4": {
            "entry":"close","stop":"latest_pivot","min_rr":1.20,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":True,
            "lock_trigger_pct":0.40,"lock_stop_pct":0.32,"cooldown_bars":4,
        },
        "rr12_lock20_cd4": {
            "entry":"close","stop":"latest_pivot","min_rr":1.20,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":True,
            "lock_trigger_pct":0.25,"lock_stop_pct":0.20,"cooldown_bars":4,
        },
        "rr10_lock27_cd4": {
            "entry":"close","stop":"latest_pivot","min_rr":1.0,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":True,
            "lock_trigger_pct":0.30,"lock_stop_pct":0.27,"cooldown_bars":4,
        },
        "baseline_lock27_cd4": {
            "entry":"close","stop":"latest_pivot","min_rr":0.0,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":True,
            "lock_trigger_pct":0.30,"lock_stop_pct":0.27,"cooldown_bars":4,
        },
        "next_open_only": {
            "entry":"next_open","expiry_bars":1,
            "stop":"latest_pivot","min_rr":0.0,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":False,
        },
        "next_open_rr12": {
            "entry":"next_open","expiry_bars":1,
            "stop":"latest_pivot","min_rr":1.20,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":False,
        },
        "next_open_rr12_lock27": {
            "entry":"next_open","expiry_bars":1,
            "stop":"latest_pivot","min_rr":1.20,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":True,
            "lock_trigger_pct":0.30,"lock_stop_pct":0.27,
        },
        "next_open_rr12_lock27_cd4": {
            "entry":"next_open","expiry_bars":1,
            "stop":"latest_pivot","min_rr":1.20,"min_reward_pct":0.0,
            "max_stop_atr":1e9,"max_stop_pct":1e9,"min_votes":4,"trail03":True,
            "lock_trigger_pct":0.30,"lock_stop_pct":0.27,"cooldown_bars":4,
        },
        # Four user hard rules; stop methods and entry methods are isolated experiments.
        "user_rules_latest_pivot": {"entry":"close","stop":"latest_pivot","min_rr":0.0,"min_reward_pct":0.50,"max_stop_atr":1e9,"max_stop_pct":1.20,"min_atr_pct":0.80,"min_volume_ratio":1.50,"min_votes":4,"trail03":False},
        "user_rules_wick50": {"entry":"close","stop":"wick50","min_rr":0.0,"min_reward_pct":0.50,"max_stop_atr":1e9,"max_stop_pct":1.20,"min_atr_pct":0.80,"min_volume_ratio":1.50,"min_votes":4,"trail03":False},
        "user_rules_wick75": {"entry":"close","stop":"wick75","min_rr":0.0,"min_reward_pct":0.50,"max_stop_atr":1e9,"max_stop_pct":1.20,"min_atr_pct":0.80,"min_volume_ratio":1.50,"min_votes":4,"trail03":False},
        "user_rules_wick90": {"entry":"close","stop":"wick90","min_rr":0.0,"min_reward_pct":0.50,"max_stop_atr":1e9,"max_stop_pct":1.20,"min_atr_pct":0.80,"min_volume_ratio":1.50,"min_votes":4,"trail03":False},
        "user_rules_nearest_pivot": {"entry":"close","stop":"nearest_pivot","min_rr":0.0,"min_reward_pct":0.50,"max_stop_atr":1e9,"max_stop_pct":1.20,"min_atr_pct":0.80,"min_volume_ratio":1.50,"min_votes":4,"trail03":False},
        "user_rules_wick75_confirm": {"entry":"confirm","expiry_bars":1,"stop":"wick75","min_rr":0.0,"min_reward_pct":0.50,"max_stop_atr":1e9,"max_stop_pct":1.20,"min_atr_pct":0.80,"min_volume_ratio":1.50,"min_votes":4,"trail03":False},
        "user_rules_wick75_pullback": {"entry":"pullback","pullback_atr":0.15,"expiry_bars":4,"stop":"wick75","min_rr":0.0,"min_reward_pct":0.50,"max_stop_atr":1e9,"max_stop_pct":1.20,"min_atr_pct":0.80,"min_volume_ratio":1.50,"min_votes":4,"trail03":False},
        "user_rules_wick75_rr075": {"entry":"close","stop":"wick75","min_rr":0.75,"min_reward_pct":0.50,"max_stop_atr":1e9,"max_stop_pct":1.20,"min_atr_pct":0.80,"min_volume_ratio":1.50,"min_votes":4,"trail03":False},
        "user_rules_wick75_rr100": {"entry":"close","stop":"wick75","min_rr":1.00,"min_reward_pct":0.50,"max_stop_atr":1e9,"max_stop_pct":1.20,"min_atr_pct":0.80,"min_volume_ratio":1.50,"min_votes":4,"trail03":False},
    }
    states = {
        name:{"positions":[],"pending":[],"trades":[],"next_trade_id":1,
              "rejected":{"quality":0,"slots":0,"duplicate":0,"cooldown":0},
              "cooldown_until":{},"signals_seen":0}
        for name in variants
    }

    def point_in_time_volume_ratio(si,t):
        if t<20: return 0.0
        hist=volumes[si,t-20:t]; cur=volumes[si,t]
        if not np.isfinite(cur) or not np.all(np.isfinite(hist)): return 0.0
        return float(cur/max(float(np.mean(hist)),1e-10))

    def wick_buffered_stop(si,t,side,stop,atr,q):
        start=max(0,t-19)
        oo=opens[si,start:t+1]; hh=highs[si,start:t+1]; ll=lows[si,start:t+1]; cc=closes[si,start:t+1]
        valid=np.isfinite(oo)&np.isfinite(hh)&np.isfinite(ll)&np.isfinite(cc)
        if not np.any(valid): return float(stop)
        if side==1: w=np.maximum(0.0,np.minimum(oo[valid],cc[valid])-ll[valid])
        else: w=np.maximum(0.0,hh[valid]-np.maximum(oo[valid],cc[valid]))
        empirical=float(np.quantile(w,q,method="lower")) if len(w) else 0.0
        extra=max(0.0,empirical-float(atr)*0.12)
        return float(stop-extra if side==1 else stop+extra)

    def variant_stop(cfg,si,t,side,raw,stop,atr,supports,resistances,j):
        mode=cfg["stop"]
        if mode=="nearest_pivot":
            if side==1 and np.isfinite(supports[j]): return float(supports[j]-atr*0.12)
            if side==-1 and np.isfinite(resistances[j]): return float(resistances[j]+atr*0.12)
        elif mode=="atr_1.5":
            return float(raw-(atr*1.5 if side==1 else -atr*1.5))
        elif mode in ("wick50","wick75","wick90"):
            return wick_buffered_stop(si,t,side,stop,atr,{"wick50":.50,"wick75":.75,"wick90":.90}[mode])
        return float(stop)

    def calc_trade_metrics(side, entry, stop, target, atr):
        if side == 1:
            risk = (entry-stop)/entry*100.0
            reward = (target-entry)/entry*100.0
        else:
            risk = (stop-entry)/entry*100.0
            reward = (entry-target)/entry*100.0
        rr = reward/risk if risk>0 else -1.0
        stop_atr = abs(entry-stop)/atr if atr>0 else 1e9
        return risk,reward,rr,stop_atr

    def passes_quality(cfg,side,entry,stop,target,atr,votes,atr_pct=0.0,volume_ratio=0.0):
        if atr_pct+1e-12 < cfg.get("min_atr_pct",0.0): return False
        if volume_ratio+1e-12 < cfg.get("min_volume_ratio",0.0): return False
        if (cfg["min_rr"]<=0 and cfg["min_reward_pct"]<=0 and cfg["max_stop_atr"]>=1e8
            and cfg.get("max_stop_pct",1e9)>=1e8 and cfg.get("min_atr_pct",0)<=0
            and cfg.get("min_volume_ratio",0)<=0 and cfg["min_votes"]<=4):
            return True
        risk,reward,rr,stop_atr=calc_trade_metrics(side,entry,stop,target,atr)
        if risk<=0 or reward<=0: return False
        if reward+1e-12 < cfg["min_reward_pct"]: return False
        if rr+1e-12 < cfg["min_rr"]: return False
        if stop_atr > cfg["max_stop_atr"]: return False
        if risk > cfg.get("max_stop_pct",1e9)+1e-12: return False
        if votes < cfg["min_votes"]: return False
        return True


    def baseline_stop_anchor_info(si, t, side, signal_entry, stop, atr, variant_name):
        if variant_name != "baseline_original":
            return {"stop_source":"not_baseline","stop_anchor_price":np.nan,
                    "stop_anchor_age_bars":-1,"qualifying_pivot_count":0}
        start=t-119
        if start < 0:
            return {"stop_source":"insufficient_history","stop_anchor_price":np.nan,
                    "stop_anchor_age_bars":-1,"qualifying_pivot_count":0}
        candidates=[]
        if side==1:
            for j in range(78,119):
                ix=start+j
                if (np.isfinite(lows[si,ix-1]) and np.isfinite(lows[si,ix]) and
                    np.isfinite(lows[si,ix+1]) and lows[si,ix]<=lows[si,ix-1] and
                    lows[si,ix]<lows[si,ix+1] and lows[si,ix]<signal_entry):
                    candidates.append((ix,float(lows[si,ix])))
            if candidates:
                ix,anchor=candidates[-1]
                expected=anchor-float(atr)*0.12
                source="latest_confirmed_pivot_low"
            else:
                ix0=t-12
                window=lows[si,ix0:t+1]
                if len(window)==13 and np.all(np.isfinite(window)):
                    off=int(np.argmin(window)); ix=ix0+off; anchor=float(window[off])
                    expected=anchor-float(atr)*0.12
                    source="13_bar_low_fallback"
                else:
                    return {"stop_source":"unmatched","stop_anchor_price":np.nan,
                            "stop_anchor_age_bars":-1,"qualifying_pivot_count":0}
        else:
            for j in range(78,119):
                ix=start+j
                if (np.isfinite(highs[si,ix-1]) and np.isfinite(highs[si,ix]) and
                    np.isfinite(highs[si,ix+1]) and highs[si,ix]>=highs[si,ix-1] and
                    highs[si,ix]>highs[si,ix+1] and highs[si,ix]>signal_entry):
                    candidates.append((ix,float(highs[si,ix])))
            if candidates:
                ix,anchor=candidates[-1]
                expected=anchor+float(atr)*0.12
                source="latest_confirmed_pivot_high"
            else:
                ix0=t-12
                window=highs[si,ix0:t+1]
                if len(window)==13 and np.all(np.isfinite(window)):
                    off=int(np.argmax(window)); ix=ix0+off; anchor=float(window[off])
                    expected=anchor+float(atr)*0.12
                    source="13_bar_high_fallback"
                else:
                    return {"stop_source":"unmatched","stop_anchor_price":np.nan,
                            "stop_anchor_age_bars":-1,"qualifying_pivot_count":0}
        tol=max(1e-10,abs(float(atr))*1e-5)
        if not np.isfinite(expected) or abs(float(stop)-expected)>tol:
            source="unmatched"
        return {"stop_source":source,"stop_anchor_price":float(anchor),
                "stop_anchor_age_bars":int(t-ix),
                "qualifying_pivot_count":len(candidates)}

    def stop_recovery_diagnostics(items):
        stopped=[p for p in items if p["exit"]=="SL"]
        horizons={"1h":4,"4h":16,"24h":96}
        rows=[]
        for p in stopped:
            si=int(p["si"]); t=int(p["exit_index"]); side=int(p["side"])
            entry=float(p["entry"]); stop=float(p["stop"]); target=float(p["target"])
            exit_close=float(closes[si,t]) if np.isfinite(closes[si,t]) else np.nan
            same_stop=(exit_close>stop) if side==1 else (exit_close<stop)
            same_entry=(exit_close>entry) if side==1 else (exit_close<entry)
            row={
                "trade_id":p["trade_id"],"symbol":p["symbol"],"side":p["side_text"],
                "stopped_utc":datetime.fromtimestamp((fetch_start+t*INTERVAL_MS)/1000,tz=timezone.utc).isoformat(),
                "entry":entry,"stop":stop,"target":target,"stop_pct":p["risk_pct"],
                "stop_atr":p["stop_atr"],"stop_source":p.get("stop_source","unknown"),
                "stop_anchor_price":p.get("stop_anchor_price",np.nan),
                "stop_anchor_age_bars":p.get("stop_anchor_age_bars",-1),
                "qualifying_pivot_count":p.get("qualifying_pivot_count",0),
                "exit_candle_close":exit_close,
                "exit_candle_reclaimed_stop":bool(same_stop),
                "exit_candle_reclaimed_entry":bool(same_entry),
            }
            for name,bars in horizons.items():
                lo=t+1; hi=min(n_times,lo+bars)
                c=closes[si,lo:hi]; h=highs[si,lo:hi]; l=lows[si,lo:hi]
                valid=(hi-lo)==bars and len(c)==bars and np.all(np.isfinite(c)) and np.all(np.isfinite(h)) and np.all(np.isfinite(l))
                row[f"eligible_{name}"]=bool(valid)
                if not valid:
                    for metric in ("reclaim_stop","reclaim_entry","two_close_entry_reclaim","target_retouch","post_stop_mfe"):
                        row[f"{metric}_{name}"]=np.nan
                    continue
                if side==1:
                    rstop=(c>stop); rentry=(c>entry)
                    retouch=bool(np.any(h>=target))
                    post_mfe=(np.max(h)/entry-1.0)*100.0
                else:
                    rstop=(c<stop); rentry=(c<entry)
                    retouch=bool(np.any(l<=target))
                    post_mfe=(entry/np.min(l)-1.0)*100.0 if np.min(l)>0 else np.nan
                two_close=bool(np.any(rentry[:-1]&rentry[1:]))
                row[f"reclaim_stop_{name}"]=bool(np.any(rstop))
                row[f"reclaim_entry_{name}"]=bool(np.any(rentry))
                row[f"two_close_entry_reclaim_{name}"]=two_close
                row[f"target_retouch_{name}"]=retouch
                row[f"post_stop_mfe_{name}"]=post_mfe
            rows.append(row)
        result={"sl_trades":len(rows)}
        def measure(field, eligible=None):
            valid=rows if eligible is None else [x for x in rows if x[eligible]]
            count=sum(bool(x[field]) for x in valid)
            return {"count":count,"denominator":len(valid),
                    "pct":round(count/len(valid)*100.0,2) if valid else None}
        if rows:
            result["exit_candle_reclaimed_stop"]=measure("exit_candle_reclaimed_stop")
            result["exit_candle_reclaimed_entry"]=measure("exit_candle_reclaimed_entry")
            for name in horizons:
                for metric in ("reclaim_stop","reclaim_entry","two_close_entry_reclaim","target_retouch"):
                    result[f"{metric}_{name}"]=measure(f"{metric}_{name}",f"eligible_{name}")
            source_counts={}
            for x in rows:
                key=x["stop_source"]
                source_counts[key]=source_counts.get(key,0)+1
            result["stop_anchor_sources"]=source_counts
            ages=[x["stop_anchor_age_bars"] for x in rows if x["stop_anchor_age_bars"]>=0]
            result["stop_anchor_age_bars_median"]=float(np.median(ages)) if ages else None
            result["stop_anchor_age_bars_p90"]=float(np.percentile(ages,90)) if ages else None
            result["stop_anchor_age_bars_mean"]=float(np.mean(ages)) if ages else None
        return result,rows

    def make_position(state, variant_name, symbol, si, side, score, signal_entry,
                      entry_raw, stop, target, atr, votes, opened_index, atr_pct, volume_ratio):
        cfg=variants[variant_name]
        entry=entry_raw*(1.0+SLIPPAGE if side==1 else 1.0-SLIPPAGE)
        # Never enter after price has already crossed the fixed structural stop/target.
        if (side==1 and not (stop < entry < target)) or (side==-1 and not (target < entry < stop)):
            state["rejected"]["quality"]+=1
            return False
        risk,reward,rr,stop_atr=calc_trade_metrics(side,entry,stop,target,atr)
        actual_atr_pct=atr/entry*100.0 if entry>0 else 0.0
        if not passes_quality(cfg,side,entry,stop,target,atr,votes,actual_atr_pct,volume_ratio):
            state["rejected"]["quality"]+=1
            return False
        trade_id=state["next_trade_id"]
        state["next_trade_id"]+=1
        lock_trigger=cfg.get("lock_trigger_pct",0.30)
        lock_stop_pct=cfg.get("lock_stop_pct",0.22)
        threshold=entry*(1.0+lock_trigger/100.0 if side==1 else 1.0/(1.0+lock_trigger/100.0))
        anchor_info=baseline_stop_anchor_info(si,opened_index,side,signal_entry,stop,atr,variant_name)
        state["positions"].append({
            "trade_id":trade_id,"variant":variant_name,"symbol":symbol,"si":si,
            **anchor_info,
            "side":side,"side_text":"LONG" if side==1 else "SHORT",
            "score":float(score),"votes":int(votes),"atr":float(atr),
            "atr_pct":float(actual_atr_pct),"volume_ratio":float(volume_ratio),
            "signal_entry":float(signal_entry),"entry":float(entry),
            "stop":float(stop),"target":float(target),"threshold":float(threshold),
            "risk_pct":float(risk),"reward_pct":float(reward),"rr":float(rr),
            "stop_atr":float(stop_atr),"lock_stop_pct":float(lock_stop_pct),
            "opened_index":int(opened_index),"opened_ms":fetch_start+opened_index*INTERVAL_MS,
            "hit03":False,"hit03_index":-1,"trail_armed":False,"lock_stop":np.nan,
            "exit":"OPEN","exit_index":-1,"exit_price":np.nan,"net_pct":np.nan,
            "mfe_pct":0.0,"mae_pct":0.0,"mfe_index":-1,"mae_index":-1,
            "hit03_60":False,"target_60":False,"sl_60":False,
        })
        return True

    def close_position(p, reason, raw_exit, t):
        side=p["side"]
        exit_fill=raw_exit*(1.0-SLIPPAGE if side==1 else 1.0+SLIPPAGE)
        gross=(exit_fill-p["entry"])/p["entry"]*100.0 if side==1 else (p["entry"]-exit_fill)/p["entry"]*100.0
        fees=FEE*(1.0+exit_fill/p["entry"])*100.0
        p["exit"]=reason
        p["exit_index"]=int(t)
        p["exit_price"]=float(raw_exit)
        p["exit_fill"]=float(exit_fill)
        p["net_pct"]=float(gross-fees)
        return p

    eval_count=0
    for t in range(first_eval, n_times, args.scan_every_bars):
        # Manage each experiment's independent open positions first.
        for name,cfg in variants.items():
            state=states[name]
            survivors=[]
            for p in state["positions"]:
                si=p["si"]
                o=opens[si,t]; hi=highs[si,t]; lo=lows[si,t]
                if not (np.isfinite(o) and np.isfinite(hi) and np.isfinite(lo)):
                    survivors.append(p); continue

                # Track maximum favourable/adverse excursion from actual slipped fill.
                if p["side"]==1:
                    fav=max(0.0,(hi/p["entry"]-1.0)*100.0)
                    adv=max(0.0,(1.0-lo/p["entry"])*100.0)
                    stop_level=p["lock_stop"] if p["trail_armed"] else p["stop"]
                    stop_touch=(o<=stop_level or lo<=stop_level)
                    target_touch=(o>=p["target"] or hi>=p["target"])
                    favourable_touch=(o>=p["threshold"] or hi>=p["threshold"])
                else:
                    fav=max(0.0,(p["entry"]/lo-1.0)*100.0) if lo>0 else 0.0
                    adv=max(0.0,(hi/p["entry"]-1.0)*100.0)
                    stop_level=p["lock_stop"] if p["trail_armed"] else p["stop"]
                    stop_touch=(o>=stop_level or hi>=stop_level)
                    target_touch=(o<=p["target"] or lo<=p["target"])
                    favourable_touch=(o<=p["threshold"] or lo<=p["threshold"])
                if fav>p["mfe_pct"]:
                    p["mfe_pct"]=fav; p["mfe_index"]=t
                if adv>p["mae_pct"]:
                    p["mae_pct"]=adv; p["mae_index"]=t

                # SL has precedence when SL and target are both inside one OHLC candle.
                if stop_touch:
                    reason="LOCK" if p["trail_armed"] else "SL"
                    state["trades"].append(close_position(p,reason,stop_level,t))
                    if cfg.get("cooldown_bars",0)>0:
                        state["cooldown_until"][si]=t+cfg["cooldown_bars"]
                    if t<=p["opened_index"]+4:
                        p["sl_60"]=True
                    continue

                if favourable_touch and not p["hit03"]:
                    p["hit03"]=True
                    p["hit03_index"]=t
                    if t<=p["opened_index"]+4:
                        p["hit03_60"]=True
                    # Activate cost-cover stop from the NEXT candle only.
                    if cfg["trail03"]:
                        p["trail_armed"]=True
                        pct=p["lock_stop_pct"]/100.0
                        p["lock_stop"]=p["entry"]*(1.0+pct if p["side"]==1 else 1.0-pct)

                if target_touch:
                    state["trades"].append(close_position(p,"TP",p["target"],t))
                    if cfg.get("cooldown_bars",0)>0:
                        state["cooldown_until"][si]=t+cfg["cooldown_bars"]
                    if t<=p["opened_index"]+4:
                        p["target_60"]=True
                    continue
                if t<=p["opened_index"]+4:
                    if p["hit03"]: p["hit03_60"]=True
                survivors.append(p)
            state["positions"]=survivors

        # Resolve prior pending pullback/confirmation entries using only the next bar data.
        for name,cfg in variants.items():
            state=states[name]
            kept=[]
            for pending in state["pending"]:
                if t>pending["expiry"]:
                    continue
                if len(state["positions"])>=MAX_POSITIONS:
                    continue
                si=pending["si"]
                o=opens[si,t]; hi=highs[si,t]; lo=lows[si,t]; close=closes[si,t]
                if not all(np.isfinite(x) for x in (o,hi,lo,close)):
                    kept.append(pending); continue
                side=pending["side"]
                fill_raw=None
                if cfg["entry"]=="pullback":
                    limit=pending["limit"]
                    if side==1 and lo<=limit:
                        fill_raw=min(limit,o) if o<=limit else limit
                    elif side==-1 and hi>=limit:
                        fill_raw=max(limit,o) if o>=limit else limit
                elif cfg["entry"]=="confirm":
                    if side==1 and close>pending["signal_entry"] and close>=o:
                        fill_raw=close
                    elif side==-1 and close<pending["signal_entry"] and close<=o:
                        fill_raw=close
                elif cfg["entry"]=="next_open":
                    # Signal was computed from the previously completed 15m candle;
                    # execute at the next candle's first traded/open price.
                    fill_raw=o
                if fill_raw is None:
                    if t<pending["expiry"]:
                        kept.append(pending)
                    continue
                make_position(state,name,pending["symbol"],si,side,pending["score"],
                    pending["signal_entry"],float(fill_raw),pending["stop"],pending["target"],
                    pending["atr"],pending["votes"],t,pending["atr_pct"],pending["volume_ratio"])
            state["pending"]=kept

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

        btc_1h=build_1h_closes(closes,btc_idx,t,4,80)
        btc_trend=0
        if btc_1h is not None:
            e9=ema_py(btc_1h,9)
            e21=ema_py(btc_1h,21)
            if e9>e21*1.001: btc_trend=1
            elif e9<e21*0.999: btc_trend=-1

        candidates=np.asarray(deep_idx,dtype=np.int64)
        ss,scores,entries,stops,targets,atrs,supports,resistances,votes_out=_scan_candidates(
            candidates,t,change_pct,btc_trend,opens,highs,lows,closes,volumes)
        sig_idx=np.flatnonzero(ss!=0)
        if len(sig_idx):
            # Each variant applies eligibility rules before selecting its own strongest 7.
            for name,cfg in variants.items():
                state=states[name]
                state["signals_seen"]+=len(sig_idx)
                eligible=[]
                for j in sig_idx:
                    si=int(candidates[j])
                    side=int(ss[j])
                    raw=float(entries[j]); atr=float(atrs[j])
                    stop=float(stops[j]); target=float(targets[j]); votes=int(votes_out[j])
                    stop=variant_stop(cfg,si,t,side,raw,stop,atr,supports,resistances,j)
                    atr_pct=atr/raw*100.0 if raw>0 else 0.0
                    volume_ratio=point_in_time_volume_ratio(si,t)
                    if cfg["entry"]=="pullback":
                        expected=raw-(atr*cfg["pullback_atr"] if side==1 else -atr*cfg["pullback_atr"])
                    else:
                        expected=raw
                    expected_fill=expected*(1.0+SLIPPAGE if side==1 else 1.0-SLIPPAGE)
                    expected_atr_pct=atr/expected_fill*100.0 if expected_fill>0 else 0.0
                    if not passes_quality(cfg,side,expected_fill,stop,target,atr,votes,expected_atr_pct,volume_ratio):
                        state["rejected"]["quality"]+=1
                        continue
                    candidate_score=float(scores[j])
                    if cfg.get("score_mode")=="votes_only":
                        candidate_score=48.0+votes*6.0
                    eligible.append((candidate_score,int(j)))
                eligible.sort(reverse=True)
                for score,j in eligible[:TOP_SIGNALS]:
                    if score<ENTRY_SCORE:
                        continue
                    si=int(candidates[j]); side=int(ss[j])
                    symbol=symbols[si]
                    if t <= state["cooldown_until"].get(si,-1):
                        state["rejected"]["cooldown"]+=1
                        continue
                    if any(p["si"]==si for p in state["positions"]) or any(p["si"]==si for p in state["pending"]):
                        state["rejected"]["duplicate"]+=1
                        continue
                    if len(state["positions"])+len(state["pending"])>=MAX_POSITIONS:
                        state["rejected"]["slots"]+=1
                        break
                    raw=float(entries[j]); atr=float(atrs[j])
                    stop=float(stops[j]); target=float(targets[j]); votes=int(votes_out[j])
                    stop=variant_stop(cfg,si,t,side,raw,stop,atr,supports,resistances,j)
                    atr_pct=atr/raw*100.0 if raw>0 else 0.0
                    volume_ratio=point_in_time_volume_ratio(si,t)
                    if cfg["entry"]=="pullback":
                        limit=raw-(atr*cfg["pullback_atr"] if side==1 else -atr*cfg["pullback_atr"])
                        state["pending"].append({
                            "si":si,"symbol":symbol,"side":side,"score":score,
                            "signal_entry":raw,"limit":limit,"stop":stop,"target":target,
                            "atr":atr,"votes":votes,"atr_pct":atr_pct,"volume_ratio":volume_ratio,
                            "expiry":min(n_times-1,t+cfg["expiry_bars"])
                        })
                    elif cfg["entry"] in ("confirm","next_open"):
                        state["pending"].append({
                            "si":si,"symbol":symbol,"side":side,"score":score,
                            "signal_entry":raw,"stop":stop,"target":target,
                            "atr":atr,"votes":votes,"atr_pct":atr_pct,"volume_ratio":volume_ratio,
                            "expiry":min(n_times-1,t+cfg["expiry_bars"])
                        })
                    else:
                        make_position(state,name,symbol,si,side,score,raw,raw,stop,target,atr,votes,t,
                            atr_pct,volume_ratio)
        eval_count+=1
        if eval_count%480==0:
            details=" ".join(f"{k}:{len(v['trades'])+len(v['positions'])}" for k,v in states.items())
            print(f"EXPERIMENT_PROGRESS={eval_count} snapshots | {details}",flush=True)

    def net_metrics(p):
        if p.get("exit_fill") is None:
            return np.nan
        return p.get("net_pct",np.nan)

    def summarize(items, name, start_index=None, end_index=None):
        cohort=[p for p in items if (start_index is None or p["opened_index"]>=start_index)
                and (end_index is None or p["opened_index"]<end_index)]
        closed=[p for p in cohort if p["exit"]!="OPEN"]
        tp=sum(p["exit"]=="TP" for p in closed)
        sl=sum(p["exit"]=="SL" for p in closed)
        locked=sum(p["exit"]=="LOCK" for p in closed)
        net=[p["net_pct"] for p in closed]
        risks=[p["risk_pct"] for p in cohort]
        rewards=[p["reward_pct"] for p in cohort]
        rrs=[p["rr"] for p in cohort]
        touch=sum(bool(p["hit03"]) for p in cohort)
        loss_touched=sum(p["exit"]=="SL" and p["hit03"] for p in closed)
        horizon=[p for p in cohort if p["opened_index"]+4<n_times]
        return {
            "cohort":name,"entries":len(cohort),"closed":len(closed),"tp":tp,"sl":sl,"locked":locked,
            "open_censored":sum(p["exit"]=="OPEN" for p in cohort),
            "tp_pct_all_entries":tp/len(cohort)*100 if cohort else 0.0,
            "sl_pct_closed":sl/len(closed)*100 if closed else 0.0,
            "hit_0_3_before_exit":touch,"hit_0_3_pct":touch/len(cohort)*100 if cohort else 0.0,
            "sl_trades_that_had_hit_0_3":loss_touched,
            "sl_trades_that_had_no_0_3":sum(p["exit"]=="SL" and not p["hit03"] for p in closed),
            "mfe_median_pct":float(np.median([p["mfe_pct"] for p in cohort])) if cohort else 0.0,
            "mae_median_pct":float(np.median([p["mae_pct"] for p in cohort])) if cohort else 0.0,
            "risk_median_pct":float(np.median(risks)) if risks else 0.0,
            "risk_p90_pct":float(np.percentile(risks,90)) if risks else 0.0,
            "reward_median_pct":float(np.median(rewards)) if rewards else 0.0,
            "rr_median":float(np.median(rrs)) if rrs else 0.0,
            "rr_below_1_count":sum(x<1.0 for x in rrs),
            "positive_net_closed":sum(x>0 for x in net),
            "positive_net_pct_closed":sum(x>0 for x in net)/len(net)*100 if net else 0.0,
            "net_sum_pct_per_equal_notional":float(np.sum(net)) if net else 0.0,
            "net_mean_pct_per_closed_trade":float(np.mean(net)) if net else 0.0,
            "net_median_pct_per_closed_trade":float(np.median(net)) if net else 0.0,
            "net_mean_R":float(np.mean([p["net_pct"]/p["risk_pct"] for p in closed if p["risk_pct"]>0])) if closed else 0.0,
            "within_60m_entries":len(horizon),
            "within_60m_0_3":sum(p["hit03_60"] for p in horizon),
            "within_60m_target":sum(p["target_60"] for p in horizon),
            "within_60m_sl":sum(p["sl_60"] for p in horizon),
            "rejected_quality":states[name]["rejected"]["quality"],
            "rejected_cooldown":states[name]["rejected"]["cooldown"],
            "signals_seen":states[name]["signals_seen"],
        }

    all_summaries={}
    train_cut=first_eval+int(args.days*0.60*96)
    for name,state in states.items():
        items=state["trades"]+state["positions"]
        all_summaries[name]={
            "all":summarize(items,name),
            "train_first_60pct":summarize(items,name,first_eval,train_cut),
            "holdout_last_40pct":summarize(items,name,train_cut,n_times),
        }
        # Detailed CSV per strategy makes false entries and exit mechanics auditable.
        fields=["trade_id","variant","symbol","side_text","score","votes","atr","atr_pct","volume_ratio","signal_entry","entry",
            "stop","target","risk_pct","reward_pct","rr","stop_atr","stop_source","stop_anchor_price",
            "stop_anchor_age_bars","qualifying_pivot_count","opened_utc","exit","exit_price",
            "exit_fill","exit_utc","net_pct","hit_0_3_before_sl","mfe_pct","mae_pct","mfe_utc","mae_utc"]
        path=outdir/f"trades_{name}.csv"
        with path.open("w",newline="") as f:
            w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
            for p in items:
                def iso(ix):
                    return "" if ix is None or ix<0 else datetime.fromtimestamp((fetch_start+ix*INTERVAL_MS)/1000,tz=timezone.utc).isoformat()
                w.writerow({
                    "trade_id":p["trade_id"],"variant":name,"symbol":p["symbol"],"side_text":p["side_text"],
                    "score":round(p["score"],4),"votes":p["votes"],"atr":p["atr"],
                    "atr_pct":p.get("atr_pct",""),"volume_ratio":p.get("volume_ratio",""),
                    "signal_entry":p["signal_entry"],"entry":p["entry"],"stop":p["stop"],"target":p["target"],
                    "risk_pct":p["risk_pct"],"reward_pct":p["reward_pct"],"rr":p["rr"],"stop_atr":p["stop_atr"],
                    "stop_source":p.get("stop_source","unknown"),"stop_anchor_price":p.get("stop_anchor_price",""),
                    "stop_anchor_age_bars":p.get("stop_anchor_age_bars",-1),"qualifying_pivot_count":p.get("qualifying_pivot_count",0),
                    "opened_utc":iso(p["opened_index"]),"exit":p["exit"],
                    "exit_price":p["exit_price"] if np.isfinite(p["exit_price"]) else "",
                    "exit_fill":p.get("exit_fill",""),"exit_utc":iso(p["exit_index"]),
                    "net_pct":p.get("net_pct",""),"hit_0_3_before_sl":p["hit03"],
                    "mfe_pct":p["mfe_pct"],"mae_pct":p["mae_pct"],
                    "mfe_utc":iso(p["mfe_index"]),"mae_utc":iso(p["mae_index"])
                })
    baseline_items=states["baseline_original"]["trades"]+states["baseline_original"]["positions"]
    stop_diag,stop_rows=stop_recovery_diagnostics(baseline_items)
    if stop_rows:
        with (outdir/"sl_recovery_baseline_original.csv").open("w",newline="") as recovery_file:
            recovery_writer=csv.DictWriter(recovery_file,fieldnames=list(stop_rows[0].keys()))
            recovery_writer.writeheader()
            recovery_writer.writerows(stop_rows)

    summary={
        "engine":"Exact V2.9 Kotlin technical scanner formulas; controlled USD-M entry/SL/TP experiments",
        "test_start_utc":datetime.fromtimestamp(eval_start_open/1000,tz=timezone.utc).isoformat(),
        "test_end_utc":datetime.fromtimestamp((last_open+INTERVAL_MS)/1000,tz=timezone.utc).isoformat(),
        "data_source":"Binance official USD-M monthly kline archive; full archived USDT-perpetual symbol set; point-in-time 24h liquidity ranking; 14-day warm-up.",
        "symbols_downloaded":len(symbols),"historical_candles_loaded":rows_loaded,
        "scan_interval_minutes":args.scan_every_bars*15,
        "fees_per_side_pct":FEE*100,"slippage_per_side_pct":SLIPPAGE*100,
        "paper_max_positions":MAX_POSITIONS,"analysis_per_snapshot":TOP_ANALYSIS,"top_signals_per_snapshot":TOP_SIGNALS,
        "holdout_split":"First 60% of 90-day window used as development period; final 40% kept as chronological holdout.",
        "variants":all_summaries,
        "stop_behavior_diagnostics":stop_diag,
        "hard_eligibility_rules":{"maximum_stop_distance_pct":1.20,"minimum_target_distance_pct":0.50,
            "minimum_atr_pct":0.80,"minimum_relative_15m_volume_ratio":1.50,
            "volume_ratio_definition":"latest completed 15m base-asset volume divided by mean of preceding 20 completed 15m bars"},
        "notes":[
            "Signals are generated only at completed 15m bar snapshots; 1h/4h context is built only from fully completed higher-timeframe bars. Entry is filled at close for baseline and next-bar logic for delayed variants.",
            "Limit pullback order is valid for up to four following 15m bars. If it fills during a bar, exit evaluation starts from the next bar to avoid intrabar look-ahead.",
            "Stop-first precedence applies whenever SL/target overlap in the same OHLC candle.",
            "A +0.3% touch arms a +0.22% gross cost-cover stop only from the following candle in the lock variant.",
            "Net return includes 0.075% fee per side and 0.05% adverse slippage on both entry and exit. Notional-weighted portfolio compounding is not modelled.",
            "Universe includes all symbols with USD-M monthly archive prefixes; eligible pairs are reconstructed at each historical snapshot using trailing 24h data. Symbols listed after the replay window have no earlier candles and are excluded by historical data checks. 15m OHLC cannot determine exact intrabar sequence.",
            "A stop-exit candle that closes back across the stop is a wick-rejection proxy; 1h/4h/24h stop, entry and target reclaims after the stop are candidate false-break/reversal diagnostics, not proof of an intentional stop hunt."
        ]
    }
    (outdir/"experiment_summary.json").write_text(json.dumps(summary,indent=2))
    rows=[]
    for name,data in all_summaries.items():
        a=data["all"]; h=data["holdout_last_40pct"]
        rows.append({
            "variant":name,"entries":a["entries"],"closed":a["closed"],"tp":a["tp"],"sl":a["sl"],"locked":a["locked"],
            "tp_pct_all":round(a["tp_pct_all_entries"],2),"hit03_pct":round(a["hit_0_3_pct"],2),
            "net_positive_pct_closed":round(a["positive_net_pct_closed"],2),
            "net_mean_pct":round(a["net_mean_pct_per_closed_trade"],3),
            "net_sum_pct":round(a["net_sum_pct_per_equal_notional"],2),
            "median_RR":round(a["rr_median"],2),"median_risk_pct":round(a["risk_median_pct"],2),
            "holdout_entries":h["entries"],"holdout_tp_pct":round(h["tp_pct_all_entries"],2),
            "holdout_net_mean_pct":round(h["net_mean_pct_per_closed_trade"],3),
        })
    with (outdir/"experiment_comparison.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    print("EXPERIMENT_SUMMARY_JSON="+json.dumps(all_summaries,sort_keys=True),flush=True)
    for row in rows:
        print("VARIANT_RESULT="+json.dumps(row,sort_keys=True),flush=True)

if __name__=="__main__":
    main()

# Historical replay script schema: V2.9_USDM_FIXED_EXITS_REPLAY_V1
