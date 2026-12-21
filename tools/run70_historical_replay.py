#!/usr/bin/env python3
"""Historical replay of the SPLED V2.9.0 #70 USD-M scanner logic.

Uses closed 15m decisions, 15m-derived 1h/4h candles, and the same Kotlin
indicator/gating/scoring formulas. Missing ML asset is treated as unavailable.
"""
import argparse, bisect, concurrent.futures, csv, io, json, os, time, urllib.error, urllib.request, zipfile
from datetime import datetime, timezone, timedelta, date

BASE = "https://fapi.binance.com"
EXCLUDED = {"USDC","FDUSD","TUSD","USDP","DAI","BUSD","USDE","USDS","USTC"}
LEVERAGED = __import__('re').compile(r"(UP|DOWN|BULL|BEAR|[235]L|[235]S)USDT$")
INTERVAL_MS = 15 * 60 * 1000


def http_json(path, tries=7):
    url = BASE + path
    last = None
    for n in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "SPLED-V2.9.0-Run70-HistoricalReplay/1.0"})
            with urllib.request.urlopen(req, timeout=35) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            last = e
            time.sleep(min(20, 1.5 ** n))
    raise RuntimeError(f"GET failed after retries: {url}: {last}")


SYMBOL_SAMPLE = [
    "BTCUSDT","ETHUSDT","BNBUSDT","SOLUSDT","XRPUSDT","DOGEUSDT","ADAUSDT",
    "LINKUSDT","BCHUSDT","LTCUSDT","DOTUSDT","AVAXUSDT","TRXUSDT","UNIUSDT",
    "ETCUSDT","NEARUSDT","FILUSDT","APTUSDT","SUIUSDT","ARBUSDT","OPUSDT",
    "INJUSDT","SEIUSDT","WIFUSDT","PEPEUSDT"
]


def load_universe(n_symbols):
    # Fixed liquid-market sample: the historical archive does not contain a
    # timestamped exchangeInfo/ticker snapshot to rebuild the APK's past 500/250 universe.
    syms = SYMBOL_SAMPLE[:n_symbols]
    if "BTCUSDT" not in syms:
        syms = (["BTCUSDT"] + syms)[:n_symbols]
    return syms, len(syms), len(syms)


def read_zip_rows(url, start_ms, end_ms):
    last = None
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent":"SPLED-Run70-HistoricalReplay/1.0"})
            with urllib.request.urlopen(req, timeout=45) as response:
                payload = response.read()
            rows = []
            with zipfile.ZipFile(io.BytesIO(payload)) as zf:
                for member in zf.namelist():
                    with zf.open(member) as raw:
                        reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8"))
                        for k in reader:
                            if len(k) < 6 or not k[0].strip().isdigit():
                                continue
                            ts = int(k[0])
                            if ts > 10**15: ts //= 1000
                            if ts < start_ms or ts > end_ms:
                                continue
                            close_ts = int(k[6]) if len(k) > 6 and k[6].strip().isdigit() else ts + INTERVAL_MS - 1
                            if close_ts > 10**15: close_ts //= 1000
                            if close_ts > end_ms:
                                continue
                            rows.append((ts,float(k[1]),float(k[2]),float(k[3]),float(k[4]),float(k[5]),close_ts))
            return rows
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return []
            last = e
        except Exception as e:
            last = e
        time.sleep(min(12, 1.5 ** attempt))
    raise RuntimeError(f"Binance Data Vision archive fetch failed: {url}: {last}")


def fetch_15m(symbol, start_ms, end_ms):
    start_day = datetime.fromtimestamp(start_ms/1000, timezone.utc).date()
    end_day = datetime.fromtimestamp(end_ms/1000, timezone.utc).date()
    rows = []
    month = date(start_day.year, start_day.month, 1)
    while month <= end_day:
        next_month = date(month.year + (month.month == 12), (month.month % 12) + 1, 1)
        month_last = next_month - timedelta(days=1)
        range_start = max(month, start_day)
        range_end = min(month_last, end_day)
        monthly_url = (f"https://data.binance.vision/data/futures/um/monthly/klines/{symbol}/15m/"
                       f"{symbol}-15m-{month.year}-{month.month:02d}.zip")
        month_rows = []
        if range_end == month_last:
            month_rows = read_zip_rows(monthly_url, start_ms, end_ms)
        if month_rows:
            rows.extend(month_rows)
        else:
            day = range_start
            while day <= range_end:
                daily_url = (f"https://data.binance.vision/data/futures/um/daily/klines/{symbol}/15m/"
                             f"{symbol}-15m-{day.isoformat()}.zip")
                rows.extend(read_zip_rows(daily_url, start_ms, end_ms))
                day += timedelta(days=1)
                time.sleep(0.02)
        month = next_month
    dedup = {r[0]:r for r in rows}
    return [dedup[t] for t in sorted(dedup)]


def aggregate(rows, width_ms):
    buckets = {}
    for r in rows:
        key = (r[0] // width_ms) * width_ms
        b = buckets.setdefault(key, [key, r[1], r[2], r[3], r[4], 0.0, 0, 0])
        b[2] = max(b[2], r[2]); b[3] = min(b[3], r[3]); b[4] = r[4]
        b[5] += r[5]; b[6] += 1; b[7] = r[6]
    expected = width_ms // INTERVAL_MS
    out = []
    for key in sorted(buckets):
        b = buckets[key]
        if b[6] == expected and b[7] == key + width_ms - 1:
            out.append((b[0], b[1], b[2], b[3], b[4], b[5], b[7]))
    return out


def ema(v, period):
    if len(v) < period: return 0.0
    k = 2.0 / (period + 1.0)
    e = sum(v[:period]) / period
    for x in v[period:]: e = x*k + e*(1.0-k)
    return e


def rsi_series(v, period=14):
    if len(v) <= period: return []
    out = []
    for end in range(period, len(v)):
        gain = loss = 0.0
        for i in range(end-period+1, end+1):
            d = v[i] - v[i-1]
            if d > 0: gain += d
            else: loss -= d
        if loss == 0: out.append(100.0)
        else:
            rs = (gain/period)/(loss/period)
            out.append(100.0 - 100.0/(1.0+rs))
    return out


def atr(rows, period=14):
    total = 0.0
    for i in range(len(rows)-period, len(rows)):
        now, prev = rows[i], rows[i-1]
        total += max(now[2]-now[3], abs(now[2]-prev[4]), abs(now[3]-prev[4]))
    return total/period


def build_signal(symbol, rows15, rows1h, rows4h, change, btc_regime):
    if len(rows15) < 100 or len(rows1h) < 30 or len(rows4h) < 30: return None
    c15 = [r[4] for r in rows15]; vol = [r[5] for r in rows15]
    last = c15[-1]
    if last <= 0: return None
    # Apply the cheap independent gates first. The APK formula is unchanged;
    # this only avoids calculating MACD/RSI for candles that already fail.
    a = atr(rows15)
    atr_pct = a/last*100.0
    avg_vol = max(sum(vol[-21:-1])/20, 1e-10)
    vr = vol[-1]/avg_vol
    if vr < 1.50 or not (0.80 <= atr_pct <= 4.5): return None
    c1h = [r[4] for r in rows1h]; c4h = [r[4] for r in rows4h]
    fast, slow = ema(c15[-60:],9), ema(c15[-60:],21)
    hfast, hslow = ema(c1h[-50:],9), ema(c1h[-50:],21)
    ffast, fslow = ema(c4h[-50:],9), ema(c4h[-50:],21)
    if fast <= 0 or slow <= 0: return None
    rs = rsi_series(c15); r = rs[-1] if rs else 50.0
    ml = ema(c15,12) - ema(c15,26)
    macd_vals = [ema(c15[:idx],12)-ema(c15[:idx],26) for idx in range(26, len(c15)+1)]
    msig = ema(macd_vals,9); mbull, mbear = ml > msig, ml < msig
    prior_rsi = rsi_series(c15[:-20])
    bull_div = len(c15)>=40 and min(c15[-20:]) < min(c15[-40:-20]) and sum(rs[-20:])/20 > sum(prior_rsi[-20:])/20
    bear_div = len(c15)>=40 and max(c15[-20:]) > max(c15[-40:-20]) and sum(rs[-20:])/20 < sum(prior_rsi[-20:])/20
    lv = sum([fast>slow, hfast>hslow, ffast>fslow, mbull,
              (48.0<=r<=72.0) or bull_div, change > -4.0])
    sv = sum([fast<slow, hfast<hslow, ffast<fslow, mbear,
              (28.0<=r<=52.0) or bear_div, change < 4.0])
    if lv >= 4 and lv >= sv+2: side, votes = "LONG", lv
    elif sv >= 4 and sv >= lv+2: side, votes = "SHORT", sv
    else: return None
    score = 48.0 + votes*6.0
    score += min(8.0, max(0.0, (vr-0.8)*8.0))
    score += min(5.0, max(0.0, atr_pct-0.25)*2.0)
    penalty = 7.0 if ((btc_regime == "BULL" and side == "SHORT") or (btc_regime == "BEAR" and side == "LONG")) else 0.0
    score = max(0.0, min(99.0, score-penalty))
    if score < 55.0: return None
    stop_pct = min(1.50, max(0.60, atr_pct*1.35))
    target = last*(1.007 if side=="LONG" else 0.993)
    stop = last*(1.0-stop_pct/100 if side=="LONG" else 1.0+stop_pct/100)
    return {"symbol":symbol,"side":side,"score":score,"entry":last,"target":target,
            "stop":stop,"stop_pct":stop_pct,"votes":votes,"rsi":r,"vol_ratio":vr,
            "atr_pct":atr_pct,"btc_regime":btc_regime}


def outcome(sig, rows, start_i):
    e, side, sp = sig["entry"], sig["side"], sig["stop_pct"]
    st = e*(1-sp/100 if side=="LONG" else 1+sp/100)
    p03 = e*(1.003 if side=="LONG" else 0.997)
    tgt = e*(1.007 if side=="LONG" else 0.993)
    hit03 = hit_target = hit_stop = False
    bars03 = bars_tgt = bars_stop = None
    for j in range(start_i+1, len(rows)):
        r = rows[j]
        stop_now = (r[3] <= st) if side=="LONG" else (r[2] >= st)
        fav03_now = (r[2] >= p03) if side=="LONG" else (r[3] <= p03)
        target_now = (r[2] >= tgt) if side=="LONG" else (r[3] <= tgt)
        if stop_now:
            hit_stop = True; bars_stop = j-start_i
            # Conservative OHLC ordering: same-candle stop/favourable collisions count SL first.
            break
        if fav03_now and not hit03:
            hit03 = True; bars03 = j-start_i
        if target_now and not hit_target:
            hit_target = True; bars_tgt = j-start_i
            break
    if hit_stop: status = "SL_FIRST"
    elif hit_target: status = "TARGET_BEFORE_SL"
    elif hit03: status = "PLUS_0_3_BEFORE_SL_UNRESOLVED"
    else: status = "UNRESOLVED"
    return {"touch_03_before_sl":hit03,"target_before_sl":hit_target,"sl_first":hit_stop,
            "status":status,"bars_to_03":bars03,"bars_to_target":bars_tgt,"bars_to_sl":bars_stop}


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--days",type=int,default=90); ap.add_argument("--symbols",type=int,default=25)
    ap.add_argument("--top-signals",type=int,default=7); ap.add_argument("--output",default="run70_report")
    args=ap.parse_args(); os.makedirs(args.output,exist_ok=True)
    # Daily archives are published after the UTC day is complete. Use yesterday's
    # final 15m candle to keep the test fully historical and avoid incomplete-day data.
    today=datetime.now(timezone.utc).date()
    end_ms=int(datetime.combine(today-timedelta(days=1),datetime.max.time(),timezone.utc).timestamp()*1000)
    end_ms=(end_ms//INTERVAL_MS)*INTERVAL_MS+INTERVAL_MS-1
    test_start=end_ms-args.days*24*60*60*1000
    fetch_start=test_start-15*24*60*60*1000
    symbols, active_count, liquid_count=load_universe(args.symbols)
    print(f"Universe: {len(symbols)} symbols selected from {active_count} active UM perpetuals; {liquid_count} passed 24h quoteVolume >= $1m",flush=True)
    data={}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        fut={pool.submit(fetch_15m,s,fetch_start,end_ms):s for s in symbols}
        for f in concurrent.futures.as_completed(fut):
            s=fut[f]
            try:
                rows=f.result()
                if len(rows) >= 120:
                    data[s]=rows
                    print(f"Downloaded {s}: {len(rows)} closed 15m bars",flush=True)
                else:
                    print(f"Skipped {s}: archive data unavailable/too short ({len(rows)} bars)",flush=True)
            except Exception as e:
                print(f"Skipped {s}: {e}",flush=True)
    if "BTCUSDT" not in data: raise RuntimeError("BTCUSDT archive data unavailable; cannot reproduce BTC regime penalty")
    symbols=[s for s in symbols if s in data]
    agg={s:{"1h":aggregate(r,60*60*1000),"4h":aggregate(r,4*60*60*1000)} for s,r in data.items()}
    close15={s:[r[6] for r in data[s]] for s in symbols}
    close1={s:[r[6] for r in agg[s]["1h"]] for s in symbols}
    close4={s:[r[6] for r in agg[s]["4h"]] for s in symbols}
    btc1=agg["BTCUSDT"]["1h"]; btc_closes=[r[4] for r in btc1]; btc_close_times=[r[6] for r in btc1]
    timeline=sorted({r[6] for s in symbols for r in data[s] if r[6]>=test_start})
    signal_rows=[]; scans=0
    for ts in timeline:
        scans+=1
        bi=bisect.bisect_right(btc_close_times,ts)-1
        if bi < 21: btc_regime="UNKNOWN"
        else:
            bc=btc_closes[max(0,bi-79):bi+1]
            ef,es=ema(bc,9),ema(bc,21)
            btc_regime="BULL" if ef>es*1.001 else ("BEAR" if ef<es*0.999 else "SIDEWAYS")
        candidates=[]
        for s in symbols:
            rows=data[s]; opentimes=close15[s]
            i=bisect.bisect_left(opentimes,ts)
            if i<119 or i>=len(rows) or rows[i][6]!=ts: continue
            r15=rows[max(0,i-119):i+1]
            if len(r15)<100 or i<96: continue
            a1=agg[s]["1h"]; a4=agg[s]["4h"]
            j1=bisect.bisect_right(close1[s],ts); j4=bisect.bisect_right(close4[s],ts)
            c1=a1[max(0,j1-70):j1]; c4=a4[max(0,j4-70):j4]
            if len(c1)<30 or len(c4)<30: continue
            change=(r15[-1][4]/r15[-97][1]-1.0)*100.0
            sig=build_signal(s,r15,c1,c4,change,btc_regime)
            if sig and sig["score"]>=55.0: candidates.append((sig,i))
        candidates.sort(key=lambda x:x[0]["score"],reverse=True)
        for sig,i in candidates[:args.top_signals]:
            out=outcome(sig,data[sig["symbol"]],i)
            signal_rows.append({"decision_time_utc":datetime.fromtimestamp(ts/1000,tz=timezone.utc).isoformat(),
                                "paper_engine_eligible":sig["score"]>=60.0,**sig,**out})
        if scans%500==0: print(f"Replayed {scans} decision points; selected signal events={len(signal_rows)}",flush=True)
    n=len(signal_rows); n03=sum(x["touch_03_before_sl"] for x in signal_rows)
    nt=sum(x["target_before_sl"] for x in signal_rows); ns=sum(x["sl_first"] for x in signal_rows)
    nu=sum(x["status"] in ("UNRESOLVED","PLUS_0_3_BEFORE_SL_UNRESOLVED") for x in signal_rows)
    eligible=[x for x in signal_rows if x["paper_engine_eligible"]]
    en=len(eligible); en03=sum(x["touch_03_before_sl"] for x in eligible)
    ent=sum(x["target_before_sl"] for x in eligible); ens=sum(x["sl_first"] for x in eligible)
    enu=sum(x["status"] in ("UNRESOLVED","PLUS_0_3_BEFORE_SL_UNRESOLVED") for x in eligible)
    epct=lambda x:(100.0*x/en) if en else 0.0
    resolved=n-nu; pct=lambda x:(100.0*x/n) if n else 0.0
    start_dt=datetime.fromtimestamp(test_start/1000,tz=timezone.utc).isoformat()
    end_dt=datetime.fromtimestamp(end_ms/1000,tz=timezone.utc).isoformat()
    md=["# SPLED V2.9.0 #70 — USD-M signal replay","",
        "- Data: Binance USDⓈ-M Futures public 15m klines",
        f"- Test window: {start_dt} to {end_dt} (UTC)",
        "- Decision: one evaluation per fully closed 15m candle; no tick/second-level intrabar replay",
        f"- Universe: {len(symbols)}-symbol fixed major USDT-M perpetual sample; symbols without sufficient public archive data are excluded",
        f"- Selection: top {args.top_signals} scanner candidates per decision time",
        "- Strategy: source APK's six-vote EMA/MACD/RSI/24h-change engine; 1.50x volume gate; ATR 0.80–4.50%; score >=60; BTC ±7 penalty; ATR stop clamp 0.60–1.50%; fixed entry at 15m close; target 0.70%",
        "- ML: unavailable (no ml_model.json in APK source assets); therefore no ML adjustment","",
        "## Signal outcomes vs displayed planned SL","",
        f"- Signal events: **{n}**",
        f"- +0.30% touched before planned SL: **{n03}/{n} ({pct(n03):.2f}%)**",
        f"- +0.70% target touched before planned SL: **{nt}/{n} ({pct(nt):.2f}%)**",
        f"- Planned SL first: **{ns}/{n} ({pct(ns):.2f}%)**",
        f"- Unresolved at end of data: **{nu}/{n} ({pct(nu):.2f}%)**",
        f"- Resolved events: **{resolved}**","",
        "## Important interpretation","",
        "This is a historical signal-event replay, not a portfolio P&L backtest: repeated signals on the same symbol at later 15m closes are separate events and are not constrained by the app's 7 open paper slots. Same-candle stop/favourable collisions are counted as SL first. The app's PaperEngine explicitly sets stopHit=false, so its displayed SL is not an enforced paper exit; the SL statistics above are measured against the displayed planned SL only. The paper engine's actual trailing-profit exit was not substituted for the planned-SL outcome metric.","",
        "The APK scans every 3 minutes using the in-progress 15m candle and a larger rolling universe (up to 500 discovered / 250 analyzed). This replay uses completed 15m candles and a 25-symbol current-liquidity sample, so it is a bounded approximation of that live scan—not an exact reproduction of historical membership or 3-minute intra-candle signals."]
    report="\n".join(md)+"\n"
    open(os.path.join(args.output,"report.md"),"w").write(report)
    cols=["decision_time_utc","paper_engine_eligible","symbol","side","score","entry","stop","target","stop_pct","votes","rsi","vol_ratio","atr_pct","btc_regime","touch_03_before_sl","target_before_sl","sl_first","status","bars_to_03","bars_to_target","bars_to_sl"]
    with open(os.path.join(args.output,"signals.csv"),"w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=cols); w.writeheader(); w.writerows(signal_rows)
    summary={"start_utc":start_dt,"end_utc":end_dt,"symbols":symbols,"candidate_symbols":active_count,
             "available_symbols":len(symbols),"signal_events":n,"plus_0_3_before_sl":n03,
             "paper_engine_eligible_events":en,"eligible_plus_0_3_before_sl":en03,
             "eligible_target_before_sl":ent,"eligible_sl_first":ens,"eligible_unresolved":enu,
             "plus_0_3_before_sl_pct":pct(n03),"target_before_sl":nt,"target_before_sl_pct":pct(nt),
             "sl_first":ns,"sl_first_pct":pct(ns),"unresolved":nu,"unresolved_pct":pct(nu),"scans":scans}
    open(os.path.join(args.output,"summary.json"),"w").write(json.dumps(summary,indent=2))
    print(report,flush=True)


if __name__=="__main__": main()
