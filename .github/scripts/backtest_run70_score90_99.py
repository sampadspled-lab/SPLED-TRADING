#!/usr/bin/env python3
"""RUN70 exact-engine historical replay. No exchange orders are sent."""
import argparse, concurrent.futures, csv, datetime as dt, io, json, math, os, re, sys, threading, time, urllib.error, urllib.parse, urllib.request, zipfile, xml.etree.ElementTree as ET
from datetime import datetime, timezone
import numpy as np

BASE = "https://fapi.binance.com"
STEP = 15 * 60 * 1000
DAY = 24 * 60 * 60 * 1000
EXCLUDED = {"USDC","FDUSD","TUSD","USDP","DAI","BUSD","USDE","USDS","USTC"}
LEVERAGED = re.compile(r"(UP|DOWN|BULL|BEAR|[235]L|[235]S)USDT$")
_lock = threading.Lock()
_last_request = 0.0

S3_BASE = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
ARCHIVE_BASE = "https://data.binance.vision"

def request_bytes(url, allow404=False):
    for attempt in range(6):
        try:
            req = urllib.request.Request(url, headers={"User-Agent":"SPLED-RUN70-Historical-Replay/1.0"})
            with urllib.request.urlopen(req, timeout=35) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404 and allow404:
                return None
            if e.code not in (429, 500, 502, 503, 504) or attempt == 5:
                raise
            time.sleep(min(20, 1.7 ** attempt))
        except Exception:
            if attempt == 5:
                raise
            time.sleep(min(20, 1.7 ** attempt))
    return None

def s3_um_daily_symbols():
    prefix="data/futures/um/daily/klines/"
    token=None
    out=set()
    while True:
        params={"list-type":"2","prefix":prefix,"delimiter":"/","max-keys":"1000"}
        if token: params["continuation-token"]=token
        url=S3_BASE+"/?"+urllib.parse.urlencode(params)
        root=ET.fromstring(request_bytes(url))
        for p in root.findall(".//{*}CommonPrefixes/{*}Prefix"):
            name=(p.text or "").rstrip("/").split("/")[-1]
            if name.endswith("USDT") and name[:-4] not in EXCLUDED and not LEVERAGED.search(name):
                out.add(name)
        nxt=root.find("{*}NextContinuationToken")
        trunc=root.find("{*}IsTruncated")
        if nxt is None or (trunc is not None and (trunc.text or "").lower()!="true"):
            break
        token=nxt.text
    return sorted(out)

def download_daily_15m(symbol, day):
    url=f"{ARCHIVE_BASE}/data/futures/um/daily/klines/{symbol}/15m/{symbol}-15m-{day}.zip"
    raw=request_bytes(url,allow404=True)
    if raw is None:
        return []
    result=[]
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        for member in zf.namelist():
            if not member.lower().endswith(".csv"):
                continue
            with zf.open(member) as stream:
                for row in csv.reader(io.TextIOWrapper(stream,encoding="utf-8")):
                    if len(row)>=8 and row[0].strip().isdigit():
                        result.append(row)
    return result

def ema(values, period):
    a = np.asarray(values, dtype=np.float64)
    if len(a) < period:
        return 0.0
    k = 2.0 / (period + 1.0)
    e = float(np.mean(a[:period]))
    for x in a[period:]:
        e = float(x) * k + e * (1.0-k)
    return e

def ema_prefix(values, period):
    a = np.asarray(values, dtype=np.float64)
    out = np.full(len(a), np.nan, dtype=np.float64)
    if len(a) < period:
        return out
    k = 2.0 / (period + 1.0)
    e = float(np.mean(a[:period]))
    out[period-1] = e
    for i in range(period, len(a)):
        e = float(a[i]) * k + e * (1.0-k)
        out[i] = e
    return out

def rsi_series(values, period=14):
    a = np.asarray(values, dtype=np.float64)
    out = []
    for end in range(period, len(a)):
        d = np.diff(a[end-period:end+1])
        gain = float(np.maximum(d, 0).sum())
        loss = float(np.maximum(-d, 0).sum())
        if loss == 0.0:
            out.append(100.0)
        else:
            rs = (gain/period) / (loss/period)
            out.append(100.0 - 100.0/(1.0+rs))
    return np.asarray(out, dtype=np.float64)

def hourly_window(close, t, bars_per_hour, count):
    bucket_start = t - (t % bars_per_hour)
    prev_last = bucket_start - 1
    idx = [prev_last - bars_per_hour*k for k in range(count-2, -1, -1)]
    idx.append(t)  # current, still-forming higher-timeframe candle, as in the app
    if idx[0] < 0:
        return None
    out = close[np.asarray(idx, dtype=np.int64)]
    if not np.all(np.isfinite(out)) or np.any(out <= 0):
        return None
    return out

def make_signal(sym, close, high, low, vol, t, change, btc_regime):
    # Mirrors RUN70 BinancePublic.buildSignal(), including app score math and ATR stops.
    if t < 119 or not np.all(np.isfinite(close[t-119:t+1])):
        return None
    c = close[t-119:t+1]
    h = high[t-119:t+1]
    l = low[t-119:t+1]
    v = vol[t-119:t+1]
    if not np.all(np.isfinite(h)) or not np.all(np.isfinite(l)) or not np.all(np.isfinite(v)):
        return None
    if np.any(c <= 0):
        return None
    # app avgVol = previous 20 bars, current bar volume / previous 20-bar mean
    avg_vol = max(float(np.mean(v[-21:-1])), 1e-10)
    volume_ratio = float(v[-1] / avg_vol)
    # app ATR uses 14 true ranges, each using its previous close
    tr = []
    for i in range(len(c)-14, len(c)):
        tr.append(max(float(h[i]-l[i]), abs(float(h[i]-c[i-1])), abs(float(l[i]-c[i-1]))))
    atr = float(sum(tr) / 14.0)
    last = float(c[-1])
    atr_pct = atr / last * 100.0
    if volume_ratio < 1.50 or not (0.80 <= atr_pct <= 4.5):
        return None

    fast = ema(c[-60:], 9)
    slow = ema(c[-60:], 21)
    h1 = hourly_window(close, t, 4, 50)
    h4 = hourly_window(close, t, 16, 50)
    if h1 is None or h4 is None:
        return None
    h_fast, h_slow = ema(h1[-50:], 9), ema(h1[-50:], 21)
    f_fast, f_slow = ema(h4[-50:], 9), ema(h4[-50:], 21)

    # Exact app RSI is a simple 14-change average, not Wilder smoothing.
    rsis = rsi_series(c)
    rsi = float(rsis[-1]) if len(rsis) else 50.0
    macd12 = ema_prefix(c, 12)
    macd26 = ema_prefix(c, 26)
    macd_values = macd12[25:] - macd26[25:]
    macd_line = float(macd_values[-1])
    macd_signal = ema(macd_values, 9)
    macd_bull, macd_bear = macd_line > macd_signal, macd_line < macd_signal

    # The RUN70 divergence compares the most recent 20 RSI points to the prior 20.
    recent_rsi = rsis[-20:]
    prior_rsi = rsi_series(c[:-20])[-20:]
    bullish_div = (len(prior_rsi) == 20 and c[-20:].min() < c[-40:-20].min()
                   and recent_rsi.mean() > prior_rsi.mean())
    bearish_div = (len(prior_rsi) == 20 and c[-20:].max() > c[-40:-20].max()
                   and recent_rsi.mean() < prior_rsi.mean())

    long_votes = sum([fast > slow, h_fast > h_slow, f_fast > f_slow, macd_bull,
                      (48.0 <= rsi <= 72.0) or bullish_div, change > -4.0])
    short_votes = sum([fast < slow, h_fast < h_slow, f_fast < f_slow, macd_bear,
                       (28.0 <= rsi <= 52.0) or bearish_div, change < 4.0])
    if long_votes >= 4 and long_votes >= short_votes + 2:
        side, votes = "LONG", long_votes
    elif short_votes >= 4 and short_votes >= long_votes + 2:
        side, votes = "SHORT", short_votes
    else:
        return None

    technical = 48.0 + votes*6.0
    technical += min(8.0, max(0.0, (volume_ratio-0.8)*8.0))
    technical += min(5.0, max(0.0, atr_pct-0.25)*2.0)
    score = min(99.0, max(0.0, technical))  # no ML model asset in this RUN70 APK
    if score < 55.0:
        return None
    if (btc_regime == "BULL" and side == "SHORT") or (btc_regime == "BEAR" and side == "LONG"):
        score = min(99.0, max(0.0, score-7.0))
    stop_pct = min(1.50, max(0.60, atr_pct*1.35))
    target = last*(1.007 if side == "LONG" else 0.993)
    stop = last*(1.0-stop_pct/100.0 if side == "LONG" else 1.0+stop_pct/100.0)
    return {"symbol":sym,"side":side,"score":score,"score_display":int(score),
            "entry":last,"target":target,"stop":stop,"stop_pct":stop_pct,
            "atr_pct":atr_pct,"volume_ratio":volume_ratio,"rsi":rsi,"votes":votes}

def resolve_signal(s, high, low, t):
    # Enforce the project maximum holding period: 168 hours = 672 x 15m bars.
    entry, side = s["entry"], s["side"]
    end = min(len(high), t + 1 + 672)
    future_high, future_low = high[t+1:end], low[t+1:end]
    if side == "LONG":
        touch_level, target_level, stop_level = entry*1.003, entry*1.007, s["stop"]
        stop_idx = np.flatnonzero(future_low <= stop_level)
        touch_idx = np.flatnonzero(future_high >= touch_level)
        target_idx = np.flatnonzero(future_high >= target_level)
    else:
        touch_level, target_level, stop_level = entry*0.997, entry*0.993, s["stop"]
        stop_idx = np.flatnonzero(future_high >= stop_level)
        touch_idx = np.flatnonzero(future_low <= touch_level)
        target_idx = np.flatnonzero(future_low <= target_level)
    si = int(stop_idx[0]) if len(stop_idx) else None
    ti = int(touch_idx[0]) if len(touch_idx) else None
    gi = int(target_idx[0]) if len(target_idx) else None
    touch_before = ti is not None and (si is None or ti < si)
    target_before = gi is not None and (si is None or gi < si)
    sl_first = si is not None and (gi is None or si <= gi)
    ambiguous = si is not None and ((ti == si) or (gi == si))
    outcome = "TARGET_FIRST" if target_before else ("SL_FIRST" if sl_first else "TIMEOUT_168H")
    return {"touch_03_before_sl":bool(touch_before),
            "target_before_sl":bool(target_before),"sl_first":bool(sl_first),
            "same_candle_ambiguous":bool(ambiguous),"outcome":outcome,
            "bars_to_03":ti+1 if ti is not None else None,
            "bars_to_target":gi+1 if gi is not None else None,
            "bars_to_sl":si+1 if si is not None else None}

def build_arrays(symbol, day_rows, date_list, warm_start, end_ms, ntime, latest_day):
    arrays=[np.full(ntime,np.nan,dtype=np.float64) for _ in range(6)]
    for day in date_list:
        rows=day_rows.get(day,[])
        for r in rows:
            try:
                ot=int(r[0])
                if ot<warm_start or ot>=end_ms:
                    continue
                ix=(ot-warm_start)//STEP
                if 0<=ix<ntime:
                    arrays[0][ix]=float(r[1])
                    arrays[1][ix]=float(r[2])
                    arrays[2][ix]=float(r[3])
                    arrays[3][ix]=float(r[4])
                    arrays[4][ix]=float(r[5])
                    arrays[5][ix]=float(r[7])
            except (ValueError,IndexError):
                continue
    return {"open":arrays[0],"high":arrays[1],"low":arrays[2],
            "close":arrays[3],"volume":arrays[4],"quote":arrays[5]}

def fetch_symbol_history(symbol, date_list, latest_rows, warm_start, end_ms, ntime, latest_day):
    day_rows={latest_day:latest_rows}
    for day in date_list:
        if day==latest_day:
            continue
        try:
            day_rows[day]=download_daily_15m(symbol,day)
        except Exception as e:
            day_rows[day]=[]
    return symbol,build_arrays(symbol,day_rows,date_list,warm_start,end_ms,ntime,latest_day)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--score-min", type=int, default=90)
    ap.add_argument("--score-max", type=int, default=99)
    ap.add_argument("--output", default="run70-score90-99-results")
    ap.add_argument("--universe", type=int, default=500)
    args = ap.parse_args()
    os.makedirs(args.output, exist_ok=True)

    print("RUN70 exact-engine replay: testing Binance public UM historical archives",flush=True)
    listed=s3_um_daily_symbols()
    print(f"S3 UM daily archive listed {len(listed)} USDT-like symbol folders",flush=True)
    if not listed:
        raise RuntimeError("No USD-M daily archive symbols returned by public S3 listing.")

    # Use the newest complete archived UTC day as the scanner's universe snapshot.
    today=dt.datetime.now(dt.timezone.utc).date()
    latest_day=None
    btc_rows=[]
    for back in range(1,6):
        candidate=(today-dt.timedelta(days=back)).isoformat()
        rows=download_daily_15m("BTCUSDT",candidate)
        if rows:
            latest_day=candidate
            btc_rows=rows
            break
    if latest_day is None:
        raise RuntimeError("Could not locate a recent complete BTCUSDT 15m daily archive.")
    print(f"Latest complete archive day: {latest_day}",flush=True)

    snapshot={}
    snapshot["BTCUSDT"]=btc_rows
    candidates=[s for s in listed if s!="BTCUSDT"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
        futs={pool.submit(download_daily_15m,s,latest_day):s for s in candidates}
        for i,f in enumerate(concurrent.futures.as_completed(futs),1):
            sym=futs[f]
            try:
                rows=f.result()
                if rows: snapshot[sym]=rows
            except Exception as e:
                pass
            if i%100==0 or i==len(futs):
                print(f"Universe snapshot {i}/{len(futs)}",flush=True)
    eligible=[]
    for sym,rows in snapshot.items():
        if not rows:
            continue
        try:
            rows=sorted(rows,key=lambda x:int(x[0]))
            open_px=float(rows[0][1]); last_px=float(rows[-1][4])
            quote_vol=sum(float(x[7]) for x in rows if len(x)>7)
            if open_px<=0 or quote_vol<1_000_000:
                continue
            move=abs((last_px/open_px-1.0)*100.0)
            eligible.append((move*.70+math.log1p(quote_vol)*.30,sym))
        except Exception:
            continue
    eligible.sort(reverse=True)
    symbols=[s for _,s in eligible[:args.universe]]
    if "BTCUSDT" not in symbols and "BTCUSDT" in snapshot:
        symbols=symbols[:max(0,args.universe-1)]+["BTCUSDT"]
    print(f"Archive snapshot eligible={len(eligible)}; selected universe={len(symbols)}; deep analysis per scan=250; emitted top=7",flush=True)
    if not symbols:
        raise RuntimeError("No active perpetual symbols found in latest daily archive.")

    latest_date=dt.date.fromisoformat(latest_day)
    end_dt=dt.datetime.combine(latest_date+dt.timedelta(days=1),dt.time.min,tzinfo=dt.timezone.utc)
    end_ms=int(end_dt.timestamp()*1000)
    eval_start=end_ms-args.days*DAY
    warm_start=( (eval_start-12*DAY)//(16*STEP) )*(16*STEP)
    timeline=np.arange(warm_start,end_ms,STEP,dtype=np.int64)
    ntime=len(timeline)
    eval_i=int((eval_start-warm_start)//STEP)
    date_list=[]
    d=dt.datetime.fromtimestamp(warm_start/1000,dt.timezone.utc).date()
    while d<=latest_date:
        date_list.append(d.isoformat())
        d+=dt.timedelta(days=1)

    data={}
    failures=[]
    workers=24
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures=[pool.submit(fetch_symbol_history,s,date_list,snapshot.get(s,[]),warm_start,end_ms,ntime,latest_day) for s in symbols]
        for i,f in enumerate(concurrent.futures.as_completed(futures),1):
            try:
                sym,arr=f.result()
                data[sym]=arr
            except Exception as e:
                failures.append({"symbol":symbols[i-1] if i-1<len(symbols) else "unknown","error":str(e)})
            if i%25==0 or i==len(symbols):
                print(f"Downloaded archive history {i}/{len(symbols)}; ready={len(data)}",flush=True)
    if not data or "BTCUSDT" not in data:
        raise RuntimeError("Historical archive data missing or BTCUSDT unavailable.")
    symbols=list(data.keys())
    close_mat=np.stack([data[s]["close"] for s in symbols])
    quote_mat=np.stack([data[s]["quote"] for s in symbols])
    qcum=np.cumsum(np.nan_to_num(quote_mat,nan=0.0),axis=1)
    qroll=qcum.copy()
    qroll[:,96:]-=qcum[:,:-96]
    qroll[:,:96]=qcum[:,:96]
    change_mat=np.full_like(close_mat,np.nan)
    change_mat[:,96:]=close_mat[:,96:]/close_mat[:,:-96]-1.0
    btc_idx=symbols.index("BTCUSDT")
    signals=[]
    all_scans=0
    for t in range(max(eval_i,300),ntime):
        current=close_mat[:,t]
        valid=np.isfinite(current)&(current>0)&np.isfinite(change_mat[:,t])&(qroll[:,t]>=1_000_000)
        idx=np.flatnonzero(valid)
        if len(idx)==0:
            all_scans+=1
            continue
        rank=np.abs(change_mat[idx,t])*100.0*.70+np.log1p(qroll[idx,t])*.30
        ranked=idx[np.argsort(rank)[::-1][:500]]
        deep=ranked[:250]
        btc_regime="UNKNOWN"
        btc_h=hourly_window(data["BTCUSDT"]["close"],t,4,80)
        if btc_h is not None:
            be9,be21=ema(btc_h,9),ema(btc_h,21)
            if be9>be21*1.001: btc_regime="BULL"
            elif be9<be21*.999: btc_regime="BEAR"
            else: btc_regime="SIDEWAYS"
        candidates=[]
        for ix in deep:
            sym=symbols[int(ix)]
            dct=data[sym]
            ch=float(change_mat[ix,t]*100.0)
            sig=make_signal(sym,dct["close"],dct["high"],dct["low"],dct["volume"],t,ch,btc_regime)
            if sig is not None:
                candidates.append(sig)
        candidates.sort(key=lambda x:x["score"],reverse=True)
        for sig in candidates[:7]:
            if args.score_min<=sig["score_display"]<=args.score_max:
                outcome=resolve_signal(sig,data[sig["symbol"]]["high"],data[sig["symbol"]]["low"],t)
                stamp=datetime.fromtimestamp(timeline[t]/1000,timezone.utc).isoformat()
                signals.append({"timestamp_utc":stamp,**sig,**outcome})
        all_scans+=1
        if all_scans%500==0:
            print(f"Replay scans: {all_scans}; qualifying signals so far: {len(signals)}",flush=True)

    fields=["timestamp_utc","symbol","side","score","score_display","entry","target","stop","stop_pct","atr_pct","volume_ratio","rsi","votes","touch_03_before_sl","target_before_sl","sl_first","same_candle_ambiguous","outcome","bars_to_03","bars_to_target","bars_to_sl"]
    csv_path=os.path.join(args.output,"signals.csv")
    with open(csv_path,"w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
        for sig in signals: w.writerow({k:sig.get(k) for k in fields})
    total=len(signals)
    touch=sum(sig["touch_03_before_sl"] for sig in signals)
    target=sum(sig["target_before_sl"] for sig in signals)
    sl=sum(sig["sl_first"] for sig in signals)
    open_end=sum(sig["outcome"]=="TIMEOUT_168H" for sig in signals)
    ambiguous=sum(sig["same_candle_ambiguous"] for sig in signals)
    summary={
      "run":"SPLED V2.9.0 RUN70 USD-M Fixed Entry",
      "market":"Binance USDT-M perpetual futures",
      "history_days":args.days,"history_end_utc_day":latest_day,
      "scan_interval":"15m closed candles",
      "requested_score_display_range":[args.score_min,args.score_max],
      "scanner_logic":"RUN70 top-500 discovery -> top-250 deep analysis -> app top-7 emitted -> displayed integer score filter",
      "universe_count_current_top500":len(symbols),
      "universe_limitation":"Universe reconstructed from the most recent complete public UM daily archive snapshot; currently active symbols only, no delisted/expired contracts.",
      "historical_rank_limitation":"24h turnover reconstructed from 96 x 15m quoteAssetVolume bars; 24h price change uses 15m close-to-close over 96 bars as a close proxy for the live ticker rolling window.",
      "scan_limitation":"Replay uses completed 15m candle snapshots; it cannot reproduce intrabar scans of a live partially-formed candle.",
      "ml_status":"No ml_model.json in RUN70 APK/source assets; technical-only score branch used.",
      "entry":"signal candle close",
      "target_pct":0.7,"touch_pct":0.3,
      "stop":"RUN70 stopPct = clamp(ATR14_pct * 1.35, 0.60, 1.50)",\n      "max_holding_period_hours":168,\n      "max_holding_period_bars":672,
      "same_candle_rule":"Conservative: when stop and target/touch are both inside one 15m OHLC candle, classify stop first.",
      "signals":total,"touch_0_3_before_sl":touch,
      "touch_0_3_rate_pct":round(100*touch/total,2) if total else None,
      "target_0_7_before_sl":target,
      "target_before_sl_rate_pct":round(100*target/total,2) if total else None,
      "sl_first":sl,"sl_first_rate_pct":round(100*sl/total,2) if total else None,
      "timeout_168h":open_end,"same_candle_ambiguous":ambiguous,
      "archive_symbols_discovered":len(listed),
      "archive_download_failed_symbols":failures,
      "scans_replayed":all_scans,
      "signals_csv":"signals.csv"
    }
    with open(os.path.join(args.output,"summary.json"),"w") as f: json.dump(summary,f,indent=2)
    with open(os.path.join(args.output,"summary.txt"),"w") as f:
        f.write("SPLED V2.9.0 RUN70 — SCORE 90/99 TO 99/99\n")
        f.write(json.dumps(summary,indent=2)+"\n")
    print("FINAL SUMMARY")
    print(json.dumps(summary,indent=2),flush=True)

if __name__=="__main__":
    main()
