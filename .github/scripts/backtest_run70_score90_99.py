#!/usr/bin/env python3
"""RUN70 exact-engine historical replay. No exchange orders are sent."""
import argparse, concurrent.futures, csv, json, math, os, re, sys, threading, time, urllib.parse, urllib.request
from datetime import datetime, timezone
import numpy as np

BASE = "https://fapi.binance.com"
STEP = 15 * 60 * 1000
DAY = 24 * 60 * 60 * 1000
EXCLUDED = {"USDC","FDUSD","TUSD","USDP","DAI","BUSD","USDE","USDS","USTC"}
LEVERAGED = re.compile(r"(UP|DOWN|BULL|BEAR|[235]L|[235]S)USDT$")
_lock = threading.Lock()
_last_request = 0.0

def request_json(path):
    global _last_request
    url = BASE + path
    for attempt in range(6):
        with _lock:
            wait = 0.16 - (time.monotonic() - _last_request)
            if wait > 0:
                time.sleep(wait)
            _last_request = time.monotonic()
        try:
            req = urllib.request.Request(url, headers={"User-Agent":"SPLED-RUN70-Historical-Replay/1.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except Exception as e:
            msg = str(e)
            if attempt == 5:
                raise RuntimeError(f"GET failed {url}: {msg}") from e
            time.sleep(min(20, 1.5 ** attempt) + (1 if "429" in msg or "418" in msg else 0))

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
    entry, side = s["entry"], s["side"]
    if side == "LONG":
        touch_level, target_level, stop_level = entry*1.003, entry*1.007, s["stop"]
        stop_idx = np.flatnonzero(low[t+1:] <= stop_level)
        touch_idx = np.flatnonzero(high[t+1:] >= touch_level)
        target_idx = np.flatnonzero(high[t+1:] >= target_level)
    else:
        touch_level, target_level, stop_level = entry*0.997, entry*0.993, s["stop"]
        stop_idx = np.flatnonzero(high[t+1:] >= stop_level)
        touch_idx = np.flatnonzero(low[t+1:] <= touch_level)
        target_idx = np.flatnonzero(low[t+1:] <= target_level)
    si = int(stop_idx[0]) if len(stop_idx) else None
    ti = int(touch_idx[0]) if len(touch_idx) else None
    gi = int(target_idx[0]) if len(target_idx) else None
    touch_before = ti is not None and (si is None or ti < si)
    target_before = gi is not None and (si is None or gi < si)
    sl_first = si is not None and (gi is None or si <= gi)
    ambiguous = si is not None and ((ti == si) or (gi == si))
    outcome = "TARGET_FIRST" if target_before else ("SL_FIRST" if sl_first else "OPEN_AT_END")
    return {"touch_03_before_sl":bool(touch_before),
            "target_before_sl":bool(target_before),"sl_first":bool(sl_first),
            "same_candle_ambiguous":bool(ambiguous),"outcome":outcome,
            "bars_to_03":ti+1 if ti is not None else None,
            "bars_to_target":gi+1 if gi is not None else None,
            "bars_to_sl":si+1 if si is not None else None}

def fetch_symbol_data(symbol, start_ms, end_ms):
    rows = []
    cursor = start_ms
    while cursor < end_ms:
        q = urllib.parse.urlencode({"symbol":symbol,"interval":"15m","startTime":cursor,"endTime":end_ms,"limit":1000})
        page = request_json("/fapi/v1/klines?"+q)
        if not page:
            break
        rows.extend(page)
        last_open = int(page[-1][0])
        nxt = last_open + STEP
        if nxt <= cursor:
            break
        cursor = nxt
        if len(page) < 1000:
            break
    return symbol, rows

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--score-min", type=int, default=90)
    ap.add_argument("--score-max", type=int, default=99)
    ap.add_argument("--output", default="run70-score90-99-results")
    ap.add_argument("--universe", type=int, default=500)
    args = ap.parse_args()
    os.makedirs(args.output, exist_ok=True)
    now = int(time.time()*1000)
    eval_start = ((now - args.days*DAY)//STEP)*STEP
    warm_start = ((eval_start - 12*DAY)//(16*STEP))*(16*STEP)
    end_ms = (now//STEP)*STEP
    timeline = np.arange(warm_start, end_ms, STEP, dtype=np.int64)
    ntime = len(timeline)
    eval_i = int((eval_start-warm_start)//STEP)

    source_path=".work/source/app/src/main/java/com/spledtrading/app/MainActivity.kt"
    if not os.path.isfile(source_path):
        raise RuntimeError(f"RUN70 transformed Android source missing: {source_path}")
    source_text=open(source_path,encoding="utf-8").read()
    asset_path=".work/source/app/src/main/assets/ml_model.json"
    if os.path.exists(asset_path):
        raise RuntimeError("ML model asset is present; replay must load its coefficients before results are valid.")
    required_markers=["private fun buildSignal","ranked.take(250)","take(7)",
                      "volumeRatio < 1.50","atrPct !in 0.80..4.5",
                      "atrPct * 1.35","last * 1.007","MlModel.predict(features)"]
    missing=[m for m in required_markers if m not in source_text]
    if missing:
        raise RuntimeError("Source fingerprint mismatch; refusing non-exact replay: "+", ".join(missing))
    print("RUN70 exact-engine replay starting", flush=True)
    info = request_json("/fapi/v1/exchangeInfo")
    tickers = request_json("/fapi/v1/ticker/24hr")
    tmap = {x["symbol"]:x for x in tickers}
    eligible = []
    for x in info.get("symbols",[]):
        sym=x.get("symbol","")
        if (x.get("status")=="TRADING" and x.get("quoteAsset")=="USDT" and
            x.get("contractType")=="PERPETUAL" and x.get("baseAsset") not in EXCLUDED and
            not LEVERAGED.search(sym)):
            row=tmap.get(sym)
            if row and float(row.get("quoteVolume",0) or 0)>=1_000_000:
                move=abs(float(row.get("priceChangePercent",0) or 0))
                qv=float(row.get("quoteVolume",0) or 0)
                eligible.append((move*.70+math.log1p(max(0,qv))*.30,sym))
    eligible.sort(reverse=True)
    symbols=[s for _,s in eligible[:args.universe]]
    print(f"Eligible current USDT-M perpetuals: {len(eligible)}; replay universe: {len(symbols)}", flush=True)
    if not symbols:
        raise RuntimeError("No eligible symbols returned by Binance.")
    data={}
    errors=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures=[pool.submit(fetch_symbol_data,s,warm_start,end_ms) for s in symbols]
        for i,f in enumerate(concurrent.futures.as_completed(futures),1):
            try:
                sym, rows=f.result()
                arrays=[np.full(ntime,np.nan,dtype=np.float64) for _ in range(6)]
                for r in rows:
                    ot=int(r[0])
                    if ot < warm_start or ot >= end_ms or int(r[6]) > now:
                        continue
                    ix=(ot-warm_start)//STEP
                    if 0<=ix<ntime:
                        arrays[0][ix]=float(r[1]); arrays[1][ix]=float(r[2]); arrays[2][ix]=float(r[3])
                        arrays[3][ix]=float(r[4]); arrays[4][ix]=float(r[5]); arrays[5][ix]=float(r[7]) if len(r)>7 else float(r[5])*float(r[4])
                data[sym]={"open":arrays[0],"high":arrays[1],"low":arrays[2],"close":arrays[3],"volume":arrays[4],"quote":arrays[5]}
            except Exception as e:
                errors.append({"symbol":symbols[i-1] if i-1<len(symbols) else "unknown","error":str(e)})
            if i%25==0 or i==len(symbols):
                print(f"Downloaded {i}/{len(symbols)} symbols; successful={len(data)} failed={len(errors)}",flush=True)
    if not data:
        raise RuntimeError("All symbol candle downloads failed.")
    symbols=list(data.keys())
    close_mat=np.stack([data[s]["close"] for s in symbols])
    quote_mat=np.stack([data[s]["quote"] for s in symbols])
    # Exact ticker quote turnover is not published historically; sum 15m quote-asset volume.
    qcum=np.cumsum(np.nan_to_num(quote_mat,nan=0.0),axis=1)
    qroll=qcum.copy()
    qroll[:,96:]-=qcum[:,:-96]
    qroll[:,:96]=qcum[:,:96]
    change_mat=np.full_like(close_mat,np.nan)
    change_mat[:,96:]=close_mat[:,96:]/close_mat[:,:-96]-1.0
    btc_idx=symbols.index("BTCUSDT") if "BTCUSDT" in symbols else None
    signals=[]
    all_scans=0
    for t in range(max(eval_i, 300), ntime):
        current=close_mat[:,t]
        valid=np.isfinite(current)&(current>0)&np.isfinite(change_mat[:,t])&(qroll[:,t]>=1_000_000)
        idx=np.flatnonzero(valid)
        if len(idx)==0:
            continue
        rank=np.abs(change_mat[idx,t])*100.0*.70+np.log1p(qroll[idx,t])*.30
        ranked=idx[np.argsort(rank)[::-1][:500]]
        deep=ranked[:250]
        btc_regime="UNKNOWN"
        if btc_idx is not None:
            btc_h=hourly_window(data["BTCUSDT"]["close"],t,4,80)
            if btc_h is not None:
                be9,be21=ema(btc_h,9),ema(btc_h,21)
                if be9>be21*1.001: btc_regime="BULL"
                elif be9<be21*.999: btc_regime="BEAR"
                else: btc_regime="SIDEWAYS"
        candidates=[]
        for ix in deep:
            sym=symbols[int(ix)]
            d=data[sym]
            ch=float(change_mat[ix,t]*100.0)
            s=make_signal(sym,d["close"],d["high"],d["low"],d["volume"],t,ch,btc_regime)
            if s is not None:
                candidates.append(s)
        candidates.sort(key=lambda x:x["score"],reverse=True)
        # App emits only top 7 candidates; the requested score filter is applied after that.
        for s in candidates[:7]:
            if args.score_min <= s["score_display"] <= args.score_max:
                future=resolve_signal(s,data[s["symbol"]]["high"],data[s["symbol"]]["low"],t)
                stamp=datetime.fromtimestamp(timeline[t]/1000,timezone.utc).isoformat()
                signals.append({"timestamp_utc":stamp,**s,**future})
        all_scans+=1
        if all_scans%500==0:
            print(f"Replay scans: {all_scans}; qualifying signals so far: {len(signals)}",flush=True)
    fields=["timestamp_utc","symbol","side","score","score_display","entry","target","stop","stop_pct","atr_pct","volume_ratio","rsi","votes","touch_03_before_sl","target_before_sl","sl_first","same_candle_ambiguous","outcome","bars_to_03","bars_to_target","bars_to_sl"]
    csv_path=os.path.join(args.output,"signals.csv")
    with open(csv_path,"w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
        for s in signals: w.writerow({k:s.get(k) for k in fields})
    total=len(signals)
    touch=sum(s["touch_03_before_sl"] for s in signals)
    target=sum(s["target_before_sl"] for s in signals)
    sl=sum(s["sl_first"] for s in signals)
    open_end=sum(s["outcome"]=="OPEN_AT_END" for s in signals)
    ambiguous=sum(s["same_candle_ambiguous"] for s in signals)
    summary={
      "run":"SPLED V2.9.0 RUN70 USD-M Fixed Entry",
      "market":"Binance USDT-M perpetual futures",
      "history_days":args.days,"scan_interval":"15m closed candles",
      "requested_score_display_range":[args.score_min,args.score_max],
      "scanner_logic":"RUN70 top-500 discovery -> top-250 deep analysis -> app top-7 emitted -> displayed integer score filter",
      "universe_count_current_top500":len(symbols),
      "universe_limitation":"Historical universe reconstructed within today's eligible active symbols; delisted/expired contracts and historical full-universe membership are unavailable.",
      "historical_rank_limitation":"24h quote turnover reconstructed from 96 x 15m quoteAssetVolume bars; 24h price change approximated by current close versus close 96 bars earlier.",
      "scan_limitation":"Replay uses completed 15m candle snapshots; it cannot reproduce intrabar scans of a live partially-formed candle.",
      "ml_status":"No ml_model.json in RUN70 APK/source assets; score uses technical-only branch, exactly as app does when MlModel.predict returns null.",
      "entry":"signal candle close",
      "target_pct":0.7,"touch_pct":0.3,
      "stop":"RUN70 stopPct = clamp(ATR14_pct * 1.35, 0.60, 1.50)",
      "same_candle_rule":"Conservative: when stop and target/touch are both inside one 15m OHLC candle, classify stop first.",
      "signals":total,"touch_0_3_before_sl":touch,
      "touch_0_3_rate_pct":round(100*touch/total,2) if total else None,
      "target_0_7_before_sl":target,
      "target_before_sl_rate_pct":round(100*target/total,2) if total else None,
      "sl_first":sl,"sl_first_rate_pct":round(100*sl/total,2) if total else None,
      "open_at_end":open_end,"same_candle_ambiguous":ambiguous,
      "download_failed_symbols":errors,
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
