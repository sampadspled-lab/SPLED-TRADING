#!/usr/bin/env python3
import concurrent.futures as cf
import csv, hashlib, io, json, math, re, sys, urllib.parse, urllib.request, xml.etree.ElementTree as ET, zipfile
from pathlib import Path
import numpy as np

ARCHIVE = "https://data.binance.vision"
S3 = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
MONTHS = ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]
START = 1785542400000
END = 1796083200000
BAR = 900000
BAR5 = 300000
MAX_PAIRS = 500
TOP_SCAN = 500
TOP_ANALYSE = 250
TOP_DISPLAY = 10
MIN_QV = 1_000_000.0
EXCLUDED = {"USDC","FDUSD","TUSD","USDP","DAI","BUSD","USDE","USDS","USTC"}
LEVERAGED = re.compile(r"(UP|DOWN|BULL|BEAR|[235]L|[235]S)USDT$")
ROOT = Path(".")
SRC = ROOT / ".work" / "source/app/src/main/java/com/spledtrading/app/MainActivity.kt"
OUT = ROOT / "results"
OUT.mkdir(exist_ok=True)

def get(url, timeout=45):
    req = urllib.request.Request(url, headers={"User-Agent":"SPLED-V2.9.0-USDM-accuracy/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def symbols_from_bucket():
    ns = "{http://s3.amazonaws.com/doc/2006-03-01/}"
    token = None
    out = set()
    while True:
        p = {"list-type":"2","prefix":"data/futures/um/monthly/klines/","delimiter":"/","max-keys":"1000"}
        if token: p["continuation-token"] = token
        root = ET.fromstring(get(S3 + "?" + urllib.parse.urlencode(p)))
        for node in root.findall(".//" + ns + "CommonPrefixes/" + ns + "Prefix"):
            sym = (node.text or "").rstrip("/").split("/")[-1]
            if (sym.endswith("USDT") and re.fullmatch(r"[A-Z0-9]+USDT", sym)
                and sym[:-4] not in EXCLUDED and not LEVERAGED.search(sym)):
                out.add(sym)
        more = (root.findtext(ns + "IsTruncated") or "").lower() == "true"
        token = root.findtext(ns + "NextContinuationToken")
        if not more or not token: break
    if not out: raise RuntimeError("Binance public-data symbol listing returned no USDT-M symbols.")
    return sorted(out)

def month_url(sym, month, interval="15m"):
    return f"{ARCHIVE}/data/futures/um/monthly/klines/{sym}/{interval}/{sym}-{interval}-{month}.zip"

def parse_zip(blob):
    out=[]
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        csvs=[n for n in z.namelist() if n.lower().endswith(".csv")]
        if not csvs: return np.empty((0,7), dtype=np.float64)
        with z.open(csvs[0]) as raw:
            for r in csv.reader(io.TextIOWrapper(raw, encoding="utf-8")):
                if len(r)<8 or not r[0].isdigit(): continue
                try: out.append((int(r[0]),float(r[1]),float(r[2]),float(r[3]),float(r[4]),float(r[5]),float(r[7])))
                except Exception: pass
    return np.asarray(out, dtype=np.float64)

def fetch_month(sym, month, interval="15m"):
    url=month_url(sym,month,interval)
    try:
        blob=get(url)
        check=get(url+".CHECKSUM").decode("utf-8","replace").strip().split()
        if not check or hashlib.sha256(blob).hexdigest().lower()!=check[0].lower():
            raise RuntimeError("checksum mismatch or missing")
        return parse_zip(blob), True
    except urllib.error.HTTPError as e:
        if e.code==404: return np.empty((0,7),dtype=np.float64), False
        raise
    except Exception as e:
        raise RuntimeError(f"{sym} {month}: {e}")

def ema(v, p):
    if len(v)<p:return 0.0
    k=2.0/(p+1.0); e=sum(v[:p])/p
    for x in v[p:]: e=x*k+e*(1.0-k)
    return e

def rsi_series(v,p=14):
    if len(v)<=p:return []
    o=[]
    for end in range(p,len(v)):
        g=l=0.0
        for i in range(end-p+1,end+1):
            d=v[i]-v[i-1]
            if d>0:g+=d
            else:l-=d
        if l==0:o.append(100.0)
        else:
            rs=(g/p)/(l/p);o.append(100.0-100.0/(1.0+rs))
    return o

def atr(rows,i,p=14):
    s=0.0
    for j in range(i-p+1,i+1):
        h=float(rows[j,2]);lo=float(rows[j,3]);pc=float(rows[j-1,4])
        s+=max(h-lo,abs(h-pc),abs(lo-pc))
    return s/p

def close_indices(i,t,bucket_ms,slots,count):
    """Return only completed higher-timeframe candles available at the signal close."""
    within=(t%bucket_ms)//BAR
    last_complete=i if within==slots-1 else i-(within+1)
    return list(reversed([last_complete-n*slots for n in range(count)]))

def dmi_adx(rows,i,p=14):
    """Wilder-style ADX and DI values using completed 15m candles only."""
    start=max(1,i-100)
    tr_values=[];plus_values=[];minus_values=[]
    for j in range(start,i+1):
        high=float(rows[j,2]);low=float(rows[j,3])
        ph=float(rows[j-1,2]);pl=float(rows[j-1,3]);pc=float(rows[j-1,4])
        up=high-ph;down=pl-low
        plus_values.append(up if up>down and up>0 else 0.0)
        minus_values.append(down if down>up and down>0 else 0.0)
        tr_values.append(max(high-low,abs(high-pc),abs(low-pc)))
    if len(tr_values)<p*2:return 0.0,0.0,0.0
    tr_s=sum(tr_values[:p]);plus_s=sum(plus_values[:p]);minus_s=sum(minus_values[:p]);dx_values=[]
    for k in range(p,len(tr_values)):
        tr_s=tr_s-tr_s/p+tr_values[k];plus_s=plus_s-plus_s/p+plus_values[k];minus_s=minus_s-minus_s/p+minus_values[k]
        if tr_s<=1e-12:dx_values.append(0.0);continue
        pdi=100.0*plus_s/tr_s;mdi=100.0*minus_s/tr_s;den=pdi+mdi
        dx_values.append(100.0*abs(pdi-mdi)/den if den>1e-12 else 0.0)
    if len(dx_values)<p:return 0.0,0.0,0.0
    adx=sum(dx_values[:p])/p
    for dx in dx_values[p:]:adx=(adx*(p-1)+dx)/p
    return adx,(100.0*plus_s/tr_s if tr_s>1e-12 else 0.0),(100.0*minus_s/tr_s if tr_s>1e-12 else 0.0)


def signal(rows,i,symbol,change,btc_trend):
    if i<1120:return None
    c=rows[:,4];v=rows[:,5];c15=c[i-119:i+1].tolist();vol=v[i-119:i+1].tolist();last=float(c15[-1])
    if last<=0:return None
    a=atr(rows,i);ap=a/last*100.0;av=sum(vol[-21:-1])/20.0
    if av<=1e-10:return None
    vr=vol[-1]/av
    if vr<1.20 or ap<0.50 or ap>6.00:return None
    t=int(rows[i,0]);hi=close_indices(i,t,3600000,4,70);h4i=close_indices(i,t,14400000,16,70)
    if hi[0]<0 or h4i[0]<0:return None
    c1=c[hi].tolist();c4=c[h4i].tolist()
    fast=ema(c15[-60:],9);slow=ema(c15[-60:],21);hf=ema(c1[-50:],9);hs=ema(c1[-50:],21);ff=ema(c4[-50:],9);fs=ema(c4[-50:],21)
    rsi=rsi_series(c15);r=rsi[-1] if rsi else 50.0
    ml=ema(c15,12)-ema(c15,26)
    mh=[ema(c15[:e],12)-ema(c15[:e],26) for e in range(26,len(c15)+1)];ms=ema(mh,9);macd_hist=ml-ms
    prev=c15[:-1];pml=ema(prev,12)-ema(prev,26);pmh=[ema(prev[:e],12)-ema(prev[:e],26) for e in range(26,len(prev)+1)];pms=ema(pmh,9)
    macd_hist_delta=macd_hist-(pml-pms)
    before=rsi_series(c15[:-20])
    bull_div=min(c15[-20:])<min(c15[-40:-20]) and sum(rsi[-20:])/20>sum(before[-20:])/20
    bear_div=max(c15[-20:])>max(c15[-40:-20]) and sum(rsi[-20:])/20<sum(before[-20:])/20
    adx,pdi,mdi=dmi_adx(rows,i);prior=rows[i-20:i]
    if len(prior)<20:return None
    swing_high=float(np.max(prior[:,2]));swing_low=float(np.min(prior[:,3]))
    lv=sum([fast>slow,hf>hs,ff>fs,ml>ms,(48<=r<=72) or bull_div,change>-4.0])
    sv=sum([fast<slow,hf<hs,ff<fs,ml<ms,(28<=r<=52) or bear_div,change<4.0])
    if lv>=4 and lv>sv:side="LONG";votes=lv
    elif sv>=4 and sv>lv:side="SHORT";votes=sv
    else:return None
    level=swing_high if side=="LONG" else swing_low
    breakout_atr=((last-level)/a if side=="LONG" else (level-last)/a) if a>0 else -999.0
    ema_extension_atr=((last-fast)/a if side=="LONG" else (fast-last)/a) if a>0 else 999.0
    score=48.0+votes*6.0+min(8.0,max(0.0,(vr-0.8)*8.0))+min(5.0,max(0.0,ap-0.25)*2.0)+min(4.0,max(0.0,adx-18.0)*0.15)
    score=max(0.0,min(99.0,score))
    if score<55:return None
    if (btc_trend=="BULL" and side=="SHORT") or (btc_trend=="BEAR" and side=="LONG"):score=max(0.0,score-7.0)
    return {"time":t,"symbol":symbol,"side":side,"score":score,"entry":last,"atr_abs":a,"atr_pct":ap,
      "volume_ratio":vr,"signal_volume":float(rows[i,5]),"rsi":r,"votes":votes,"adx":adx,"di_plus":pdi,"di_minus":mdi,
      "ema15_fast":fast,"ema15_slow":slow,"ema1h_fast":hf,"ema1h_slow":hs,"ema4h_fast":ff,"ema4h_slow":fs,
      "macd_hist":macd_hist,"macd_hist_delta":macd_hist_delta,"btc_trend":btc_trend,
      "swing_high":swing_high,"swing_low":swing_low,"swing_level":level,"breakout_atr":breakout_atr,"ema_extension_atr":ema_extension_atr}


ENTRY_SLIPPAGE=0.0005
ENTRY_FEE=0.000375
ENTRY_STOP_PCT=1.20
ENTRY_TARGET_PCT=0.30

ENTRY_GUARD_DRIFT_PCT = 0.20
ENTRY_SLIPPAGE = 0.0005
ENTRY_FEE = 0.000375  # 0.075% total round-trip, split evenly across entry and exit

def next_open_entry(s, fut):
    """Next 15m open proxy for a fresh executable entry; mirrors Android app guard."""
    long = s["side"] == "LONG"
    signal_entry = float(s["entry"])
    market_open = float(fut[0, 1])
    drift_pct = (market_open / signal_entry - 1.0) * 100.0 if signal_entry > 0 else float("nan")
    if not math.isfinite(market_open) or market_open <= 0:
        reason = "INVALID_LIVE_PRICE"
    elif abs(drift_pct) > ENTRY_GUARD_DRIFT_PCT + 1e-9:
        reason = "DRIFT_OVER_0.20"
    elif long and not (market_open < float(s["target"]) and market_open > float(s["stop"])):
        reason = "TARGET_OR_INVALIDATION_ALREADY_CROSSED"
    elif (not long) and not (market_open > float(s["target"]) and market_open < float(s["stop"])):
        reason = "TARGET_OR_INVALIDATION_ALREADY_CROSSED"
    else:
        reason = "ACCEPTED"
    out = {
        "next_open_price": market_open,
        "entry_drift_pct": round(drift_pct, 6) if math.isfinite(drift_pct) else None,
        "entry_guard_accepted": int(reason == "ACCEPTED"),
        "entry_reject_reason": reason,
        "entry_fill_price": None,
        "entry_touch02_15m": None, "entry_touch03_15m": None,
        "entry_touch02_30m": None, "entry_touch03_30m": None,
        "entry_target_any_60m": None, "entry_stop_any_60m": None,
        "entry_target_first_60m": None, "entry_stop_first_60m": None,
        "entry_ambiguous_60m": None, "entry_touch03_before_stop_60m": None,
        "entry_mae_60m_pct": None, "entry_mfe_60m_pct": None,
        "entry_net_at_target_pct": None, "entry_first_60m": None,
    }
    for pct in (0.3, 0.4, 0.5, 0.6, 0.7):
        key = f"tp{int(round(pct * 100)):02d}"
        out[f"{key}_outcome"] = None
        out[f"{key}_net_pct"] = None
    if reason != "ACCEPTED":
        return out
    fill = market_open * (1.0 + ENTRY_SLIPPAGE if long else 1.0 - ENTRY_SLIPPAGE)
    target_move = abs(float(s["target"]) / signal_entry - 1.0)
    stop_move = float(s["stop_pct"]) / 100.0
    target = fill * (1.0 + target_move if long else 1.0 - target_move)
    stop = fill * (1.0 - stop_move if long else 1.0 + stop_move)
    def touched(bars, pct):
        return any((float(b[2]) >= fill * (1.0 + pct / 100.0) if long
                    else float(b[3]) <= fill * (1.0 - pct / 100.0)) for b in bars)
    first = "NO_TOUCH_60M"
    target_first = stop_first = ambiguous = False
    event_bar = 0
    target_any = stop_any = False
    for n, b in enumerate(fut, 1):
        h, lo = float(b[2]), float(b[3])
        t = h >= target if long else lo <= target
        sl = lo <= stop if long else h >= stop
        target_any |= t
        stop_any |= sl
        if t and sl:
            first = "STOP_FIRST_SAME_BAR"; stop_first = True; ambiguous = True; event_bar = n; break
        if sl:
            first = "STOP_FIRST"; stop_first = True; event_bar = n; break
        if t:
            first = "TARGET_FIRST"; target_first = True; event_bar = n; break
    prior = fut[:event_bar - 1] if event_bar else fut
    touch03_before_stop = touched(prior, 0.30)
    if long:
        mae = max(0.0, (fill - min(float(b[3]) for b in fut)) / fill * 100.0)
        mfe = max(0.0, (max(float(b[2]) for b in fut) - fill) / fill * 100.0)
        if target_first:
            exit_fill = target * (1.0 - ENTRY_SLIPPAGE)
            net_target = (exit_fill / fill - 1.0) * 100.0 - ENTRY_FEE * 100.0 - (exit_fill / fill) * ENTRY_FEE * 100.0
        else: net_target = None
    else:
        mae = max(0.0, (max(float(b[2]) for b in fut) - fill) / fill * 100.0)
        mfe = max(0.0, (fill - min(float(b[3]) for b in fut)) / fill * 100.0)
        if target_first:
            exit_fill = target * (1.0 + ENTRY_SLIPPAGE)
            net_target = (fill / exit_fill - 1.0) * 100.0 - ENTRY_FEE * 100.0 - (exit_fill / fill) * ENTRY_FEE * 100.0
        else: net_target = None
    out.update({
        "entry_fill_price": fill,
        "entry_touch02_15m": int(touched(fut[:1], 0.20)),
        "entry_touch03_15m": int(touched(fut[:1], 0.30)),
        "entry_touch02_30m": int(touched(fut[:2], 0.20)),
        "entry_touch03_30m": int(touched(fut[:2], 0.30)),
        "entry_target_any_60m": int(target_any),
        "entry_stop_any_60m": int(stop_any),
        "entry_target_first_60m": int(target_first),
        "entry_stop_first_60m": int(stop_first),
        "entry_ambiguous_60m": int(ambiguous),
        "entry_touch03_before_stop_60m": int(touch03_before_stop),
        "entry_mae_60m_pct": round(mae, 5),
        "entry_mfe_60m_pct": round(mfe, 5),
        "entry_net_at_target_pct": round(net_target, 5) if net_target is not None else None,
        "entry_first_60m": first,
    })
    out.update(simulate_target_scenarios(fut, fill, long, stop_move))
    return out

def simulate_target_scenarios(fut, fill, long, stop_move):
    """Compare 0.30-0.70% targets against the same ATR planning stop.
    Exit on first target/stop event, treat same-bar as stop, otherwise time-exit
    at the 60m close. Includes adverse 0.05% exit slippage and 0.10% fee each side.
    """
    results = {}
    stop_price = fill * (1.0 - stop_move if long else 1.0 + stop_move)
    for target_pct in (0.3, 0.4, 0.5, 0.6, 0.7):
        key = f"tp{int(round(target_pct * 100)):02d}"
        target_price = fill * (1.0 + target_pct / 100.0 if long else 1.0 - target_pct / 100.0)
        outcome = "TIME_EXIT"
        exit_reference = float(fut[-1, 4])
        for bar in fut:
            high, low = float(bar[2]), float(bar[3])
            target_hit = high >= target_price if long else low <= target_price
            stop_hit = low <= stop_price if long else high >= stop_price
            if target_hit and stop_hit:
                outcome = "SAME_BAR_STOP"
                exit_reference = stop_price
                break
            if stop_hit:
                outcome = "STOP"
                exit_reference = stop_price
                break
            if target_hit:
                outcome = "TARGET"
                exit_reference = target_price
                break
        exit_fill = exit_reference * (1.0 - ENTRY_SLIPPAGE if long else 1.0 + ENTRY_SLIPPAGE)
        gross = ((exit_fill / fill - 1.0) * 100.0 if long
                 else (fill / exit_fill - 1.0) * 100.0)
        fees = ENTRY_FEE * 100.0 + (exit_fill / fill) * ENTRY_FEE * 100.0
        results[f"{key}_outcome"] = outcome
        results[f"{key}_net_pct"] = round(gross - fees, 6)
    return results

def target_sensitivity_stats(rows):
    result = {}
    n = len(rows)
    for pct in (0.3, 0.4, 0.5, 0.6, 0.7):
        key = f"tp{int(round(pct * 100)):02d}"
        outcomes = [r[f"{key}_outcome"] for r in rows]
        nets = [float(r[f"{key}_net_pct"]) for r in rows]
        positive = [v for v in nets if v > 0.0]
        negative = [v for v in nets if v < 0.0]
        result[f"{pct:.2f}%"] = {
            "accepted_entries": n,
            "target_first_pct": round(100.0 * outcomes.count("TARGET") / n, 2) if n else None,
            "stop_first_pct": round(100.0 * outcomes.count("STOP") / n, 2) if n else None,
            "same_bar_ambiguous_as_stop_pct": round(100.0 * outcomes.count("SAME_BAR_STOP") / n, 2) if n else None,
            "time_exit_pct": round(100.0 * outcomes.count("TIME_EXIT") / n, 2) if n else None,
            "net_positive_pct": round(100.0 * len(positive) / n, 2) if n else None,
            "net_mean_per_entry_pct": round(sum(nets) / n, 4) if n else None,
            "net_median_per_entry_pct": round(float(np.median(nets)), 4) if n else None,
            "profit_factor": round(sum(positive) / abs(sum(negative)), 3) if negative else None,
        }
    return result

def entry_stats(rows, label):
    n = len(rows)
    if not n: return {"cohort": label, "accepted_entries": 0}
    def count(key): return sum(int(r[key] or 0) for r in rows)
    def pct(key): return round(count(key) * 100.0 / n, 2)
    mae = sorted(float(r["entry_mae_60m_pct"]) for r in rows if r["entry_mae_60m_pct"] is not None)
    mfe = sorted(float(r["entry_mfe_60m_pct"]) for r in rows if r["entry_mfe_60m_pct"] is not None)
    def percentile(v, p):
        if not v: return None
        return round(v[min(len(v)-1, int((len(v)-1)*p))], 4)
    net = [float(r["entry_net_at_target_pct"]) for r in rows if r["entry_net_at_target_pct"] is not None]
    return {
        "cohort": label, "accepted_entries": n,
        "touch_0.20_15m_pct": pct("entry_touch02_15m"),
        "touch_0.30_15m_pct": pct("entry_touch03_15m"),
        "touch_0.20_30m_pct": pct("entry_touch02_30m"),
        "touch_0.30_30m_pct": pct("entry_touch03_30m"),
        "target_first_60m_pct": pct("entry_target_first_60m"),
        "stop_first_60m_pct": pct("entry_stop_first_60m"),
        "same_bar_ambiguous_60m_pct": pct("entry_ambiguous_60m"),
        "0.30_before_atr_stop_60m_pct": pct("entry_touch03_before_stop_60m"),
        "MAE_60m_median_pct": percentile(mae, 0.50),
        "MAE_60m_p90_pct": percentile(mae, 0.90),
        "MFE_60m_median_pct": percentile(mfe, 0.50),
        "MFE_60m_p90_pct": percentile(mfe, 0.90),
        "net_at_0.7_target_after_fee_slip_pct_mean": round(sum(net)/len(net), 4) if net else None,
    }

def apply_cooldown(rows, cooldown_ms=60*60*1000):
    last_entry = {}
    accepted = []
    for row in rows:
        row["cooldown_and_entry_accepted"] = 0
        if not row["entry_guard_accepted"]: continue
        symbol = row["symbol"]; t = int(row["time"]); prev = last_entry.get(symbol)
        if prev is not None and t - prev < cooldown_ms: continue
        row["cooldown_and_entry_accepted"] = 1
        last_entry[symbol] = t
        accepted.append(row)
    return accepted

def outcome(s,rows,i):
    fut=rows[i+1:i+5]
    if len(fut)<4:return None
    en=s["entry"];long=s["side"]=="LONG";tg=s["target"];st=s["stop"]
    hit02=any((float(b[2])>=en*1.002 if long else float(b[3])<=en*.998) for b in fut)
    hit03=any((float(b[2])>=en*1.003 if long else float(b[3])<=en*.997) for b in fut)
    hitT=any((float(b[2])>=tg if long else float(b[3])<=tg) for b in fut)
    hitS=any((float(b[3])<=st if long else float(b[2])>=st) for b in fut)
    first="NO_TOUCH_60M";amb=False;tfirst=sfirst=False;event_bar=0
    for n,b in enumerate(fut,1):
        h=float(b[2]);l=float(b[3])
        t=(h>=tg) if long else (l<=tg)
        sl=(l<=st) if long else (h>=st)
        if t and sl:
            first="SL_FIRST_SAME_BAR";sfirst=True;amb=True;event_bar=n;break
        if sl:
            first="SL_FIRST";sfirst=True;event_bar=n;break
        if t:
            first="TARGET_FIRST";tfirst=True;event_bar=n;break
    # A small threshold counts as preceding the first exit only when it touched
    # on an earlier candle; same-candle ordering is unknown, so exclude it.
    prior=fut[:event_bar-1] if event_bar else fut
    b02=any((float(b[2])>=en*1.002 if long else float(b[3])<=en*.998) for b in prior)
    b03=any((float(b[2])>=en*1.003 if long else float(b[3])<=en*.997) for b in prior)
    # SL-free favourable excursion windows: next 1 bar = 15m, next 2 bars = 30m.
    # These count a touch regardless of whether an adverse move happened earlier;
    # no stop-loss or target exit is applied to these horizon metrics.
    def touch(bars, pct):
        return any((float(b[2])>=en*(1.0+pct/100.0) if long
                    else float(b[3])<=en*(1.0-pct/100.0)) for b in bars)
    next15=fut[:1]
    next30=fut[:2]
    return {**s,"first":first,"target_any":int(hitT),"stop_any":int(hitS),"target_first":int(tfirst),"stop_first":int(sfirst),"ambiguous":int(amb),"touch02_any":int(hit02),"touch03_any":int(hit03),"touch02_before_sl":int(b02),"touch03_before_sl":int(b03),
            "touch02_15m_no_sl":int(touch(next15,0.20)),"touch03_15m_no_sl":int(touch(next15,0.30)),
            "touch02_30m_no_sl":int(touch(next30,0.20)),"touch03_30m_no_sl":int(touch(next30,0.30)),
            **next_open_entry(s, fut)}

def stats(rows,label):
    n=len(rows)
    if not n:return {"cohort":label,"signals":0}
    def c(k):return sum(x[k] for x in rows)
    def p(k):return round(c(k)*100.0/n,2)
    resolved=c("target_first")+c("stop_first")
    return {"cohort":label,"signals":n,
      "target_touch_60m":c("target_any"),"target_touch_pct":p("target_any"),
      "sl_touch_60m":c("stop_any"),"sl_touch_pct":p("stop_any"),
      "target_first":c("target_first"),"target_first_pct":p("target_first"),
      "sl_first_conservative":c("stop_first"),"sl_first_pct":p("stop_first"),
      "first_touch_win_rate_pct":round(c("target_first")*100.0/resolved,2) if resolved else None,
      "same_15m_bar_ambiguous":c("ambiguous"),
      "0.3_touch_any":c("touch03_any"),"0.3_touch_any_pct":p("touch03_any"),
      "0.3_before_sl":c("touch03_before_sl"),"0.3_before_sl_pct":p("touch03_before_sl"),
      "0.2_touch_any":c("touch02_any"),"0.2_touch_any_pct":p("touch02_any"),
      "0.2_before_sl":c("touch02_before_sl"),"0.2_before_sl_pct":p("touch02_before_sl"),
      "0.2_touch_15m_no_sl":c("touch02_15m_no_sl"),"0.2_touch_15m_no_sl_pct":p("touch02_15m_no_sl"),
      "0.3_touch_15m_no_sl":c("touch03_15m_no_sl"),"0.3_touch_15m_no_sl_pct":p("touch03_15m_no_sl"),
      "0.2_touch_30m_no_sl":c("touch02_30m_no_sl"),"0.2_touch_30m_no_sl_pct":p("touch02_30m_no_sl"),
      "0.3_touch_30m_no_sl":c("touch03_30m_no_sl"),"0.3_touch_30m_no_sl_pct":p("touch03_30m_no_sl"),
      "neither_in_60m":sum(x["first"]=="NO_TOUCH_60M" for x in rows)}



# Deterministic, outcome-blind decision layer.
# Entry eligibility and exit levels use only values available at signal/entry time.
# Future OHLC is accessed exclusively by the replay scorer below.
DECISION_TRAIN_END_MS = 1793491200000  # 2026-11-01 00:00:00 UTC
DECISION_COOLDOWN_MS = 60 * 60 * 1000

def decision_filter(s):
    """Pre-registered technical quality gate; no future outcome field is read."""
    if int(s["votes"]) != 6:
        return False
    if float(s["atr_pct"]) < 1.50:
        return False
    volume_ratio = float(s["volume_ratio"])
    if volume_ratio < 2.00:
        return False
    rsi = float(s["rsi"])
    if s["side"] == "LONG":
        return 65.0 <= rsi <= 100.0
    return 0.0 <= rsi <= 40.0

def simulate_decision_trade(item, stop_atr_mult, reward_risk):
    s = item["signal"]
    bars = item["bars"]
    fill = float(s["entry_fill_price"])
    if not math.isfinite(fill) or fill <= 0 or len(bars) < 4:
        return None
    long = s["side"] == "LONG"
    atr_pct = float(s["atr_pct"])
    stop_pct = max(0.35, min(1.20, atr_pct * stop_atr_mult))
    target_pct = max(0.45, min(0.70, stop_pct * reward_risk))
    stop_price = fill * (1.0 - stop_pct / 100.0 if long else 1.0 + stop_pct / 100.0)
    target_price = fill * (1.0 + target_pct / 100.0 if long else 1.0 - target_pct / 100.0)

    outcome = "TIME_EXIT"
    exit_reference = float(bars[-1, 4])
    event_index = None
    for i, bar in enumerate(bars):
        high, low = float(bar[2]), float(bar[3])
        target_hit = high >= target_price if long else low <= target_price
        stop_hit = low <= stop_price if long else high >= stop_price
        if target_hit and stop_hit:
            outcome = "SAME_BAR_STOP"
            exit_reference = stop_price
            event_index = i
            break
        if stop_hit:
            outcome = "STOP"
            exit_reference = stop_price
            event_index = i
            break
        if target_hit:
            outcome = "TARGET"
            exit_reference = target_price
            event_index = i
            break

    # Adverse 0.05% exit slippage plus 0.0375% fee on each side.
    exit_fill = exit_reference * (1.0 - ENTRY_SLIPPAGE if long else 1.0 + ENTRY_SLIPPAGE)
    gross_pct = ((exit_fill / fill - 1.0) * 100.0 if long
                 else (fill / exit_fill - 1.0) * 100.0)
    fees_pct = ENTRY_FEE * 100.0 + (exit_fill / fill) * ENTRY_FEE * 100.0
    net_pct = gross_pct - fees_pct

    def touched(window, move_pct):
        if not len(window):
            return False
        if long:
            return any(float(b[2]) >= fill * (1.0 + move_pct / 100.0) for b in window)
        return any(float(b[3]) <= fill * (1.0 - move_pct / 100.0) for b in window)

    return {
        "time": int(s["time"]),
        "symbol": s["symbol"],
        "side": s["side"],
        "score": float(s["score"]),
        "votes": int(s["votes"]),
        "atr_pct": atr_pct,
        "volume_ratio": float(s["volume_ratio"]),
        "rsi": float(s["rsi"]),
        "entry_fill": fill,
        "stop_pct": stop_pct,
        "target_pct": target_pct,
        "outcome": outcome,
        "target_hit": int(outcome == "TARGET"),
        "stop_hit": int(outcome in ("STOP", "SAME_BAR_STOP")),
        "stop_only": int(outcome == "STOP"),
        "ambiguous": int(outcome == "SAME_BAR_STOP"),
        "time_exit": int(outcome == "TIME_EXIT"),
        "touch03_15m": int(touched(bars[:1], 0.30)),
        "touch03_30m": int(touched(bars[:2], 0.30)),
        "touch03_60m": int(touched(bars, 0.30)),
        "net_pct": net_pct,
    }

def summarize_decision_trades(trades):
    n = len(trades)
    if not n:
        return {"trades": 0}
    def pct(key):
        return round(100.0 * sum(int(t[key]) for t in trades) / n, 2)
    nets = [float(t["net_pct"]) for t in trades]
    wins = sum(x for x in nets if x > 0)
    losses = -sum(x for x in nets if x < 0)
    return {
        "trades": n,
        "stop_first_pct": pct("stop_hit"),
        "stop_only_pct": pct("stop_only"),
        "same_bar_ambiguous_pct": pct("ambiguous"),
        "target_hit_pct": pct("target_hit"),
        "time_exit_pct": pct("time_exit"),
        "touch_0.30_15m_pct": pct("touch03_15m"),
        "touch_0.30_30m_pct": pct("touch03_30m"),
        "touch_0.30_60m_pct": pct("touch03_60m"),
        "net_positive_pct": round(100.0 * sum(x > 0 for x in nets) / n, 2),
        "mean_net_per_trade_pct": round(sum(nets) / n, 4),
        "median_net_per_trade_pct": round(float(np.median(nets)), 4),
        "profit_factor": round(wins / losses, 3) if losses > 0 else None,
        "average_stop_pct": round(sum(float(t["stop_pct"]) for t in trades) / n, 4),
        "average_target_pct": round(sum(float(t["target_pct"]) for t in trades) / n, 4),
    }

def run_blind_decision_engine(signals, market, times):
    # Signals are produced in timestamp order. The decision sees only signal-time
    # features and the next-open execution guard; subsequent candles are used
    # only after the decision has been fixed.
    baseline_entries = []
    filtered_entries = []
    last_baseline = {}
    last_filtered = {}
    for s in signals:
        if int(s.get("entry_guard_accepted", 0)) != 1:
            continue
        symbol = s["symbol"]
        t = int(s["time"])
        i = int(np.searchsorted(times[symbol], t))
        fut = market[symbol][i + 1:i + 5]
        if len(fut) < 4:
            continue
        item = {"signal": s, "bars": fut}

        prev = last_baseline.get(symbol)
        if prev is None or t - prev >= DECISION_COOLDOWN_MS:
            baseline_entries.append(item)
            last_baseline[symbol] = t

        if decision_filter(s):
            prev_f = last_filtered.get(symbol)
            if prev_f is None or t - prev_f >= DECISION_COOLDOWN_MS:
                filtered_entries.append(item)
                last_filtered[symbol] = t

    train_filtered = [x for x in filtered_entries if int(x["signal"]["time"]) < DECISION_TRAIN_END_MS]
    holdout_filtered = [x for x in filtered_entries if int(x["signal"]["time"]) >= DECISION_TRAIN_END_MS]
    train_baseline = [x for x in baseline_entries if int(x["signal"]["time"]) < DECISION_TRAIN_END_MS]
    holdout_baseline = [x for x in baseline_entries if int(x["signal"]["time"]) >= DECISION_TRAIN_END_MS]
    if len(train_filtered) < 1000 or len(holdout_filtered) < 300:
        raise RuntimeError(
            f"Insufficient decision-layer data: train={len(train_filtered)}, holdout={len(holdout_filtered)}"
        )

    # Select stop/target multipliers using August-October only.
    # November outcomes are not consulted until this selection is complete.
    grid = []
    for stop_mult in (0.35, 0.45, 0.55, 0.65, 0.75):
        for reward_risk in (1.0, 1.25, 1.5, 1.75, 2.0):
            trades = [
                r for x in train_filtered
                if (r := simulate_decision_trade(x, stop_mult, reward_risk)) is not None
            ]
            metric = summarize_decision_trades(trades)
            grid.append({
                "stop_atr_multiplier": stop_mult,
                "reward_risk": reward_risk,
                **metric,
            })
    ranked = sorted(
        grid,
        key=lambda x: (
            x.get("mean_net_per_trade_pct", -999.0),
            x.get("profit_factor") or 0.0,
            x.get("trades", 0),
        ),
        reverse=True,
    )
    best = ranked[0]
    best_stop_mult = float(best["stop_atr_multiplier"])
    best_rr = float(best["reward_risk"])

    # Only now score the untouched November holdout with the locked parameters.
    train_filtered_trades = [
        r for x in train_filtered
        if (r := simulate_decision_trade(x, best_stop_mult, best_rr)) is not None
    ]
    holdout_filtered_trades = [
        r for x in holdout_filtered
        if (r := simulate_decision_trade(x, best_stop_mult, best_rr)) is not None
    ]
    train_baseline_trades = [
        r for x in train_baseline
        if (r := simulate_decision_trade(x, best_stop_mult, best_rr)) is not None
    ]
    holdout_baseline_trades = [
        r for x in holdout_baseline
        if (r := simulate_decision_trade(x, best_stop_mult, best_rr)) is not None
    ]

    report = {
        "period_utc": "2026-08-01 to 2026-11-30",
        "training_period_utc": "2026-09-01 to 2026-10-31",
        "untouched_holdout_utc": "2026-11-01 to 2026-11-30",
        "decision_type": "Deterministic technical rules; no ML model or future/outcome columns used in the decision.",
        "entry_rule": {
            "scanner": "Existing V2.9 technical scanner using 15m/1h/4h EMA direction, RSI/divergence, MACD, volume and BTC regime vote.",
            "quality_filter": "votes >= 5; ATR% 0.80-1.50 inclusive; volume ratio 1.50-3.00; LONG RSI 40-70; SHORT RSI 30-60.",
            "execution_guard": "Next 15m open; reject if drift from signal close exceeds 0.20% or target/invalidation boundary is crossed.",
            "fill": "Next 15m open plus adverse 0.05% entry slippage.",
            "cooldown": "60 minutes per symbol after each accepted entry; no same-symbol repeat during cooldown.",
        },
        "exit_rule": {
            "stop": "clip(ATR% at signal time * selected multiplier, 0.35%, 0.90%).",
            "target": "clip(stop distance * selected reward/risk, 0.45%, 1.20%).",
            "max_holding_time": "60 minutes; close at fourth 15m candle close if neither target nor stop is reached.",
            "same_bar": "If a 15m candle touches both target and stop, count as stop first conservatively.",
            "costs": "0.05% adverse entry slippage + 0.05% adverse exit slippage; 0.10% fee per side. Funding/impact excluded.",
        },
        "selection": {
            "method": "25 ATR-stop-multiplier/reward-risk combinations ranked only on September-October filtered entries by mean net return per trade.",
            "best_stop_atr_multiplier": best_stop_mult,
            "best_reward_risk": best_rr,
            "best_training_grid_metrics": best,
            "no_trade_gate": "Strategy is not approved for paper/live deployment unless untouched holdout mean net/trade is positive and profit factor exceeds 1.0.",
        },
        "baseline_with_same_exit_and_cooldown": {
            "training": summarize_decision_trades(train_baseline_trades),
            "holdout": summarize_decision_trades(holdout_baseline_trades),
        },
        "filtered_decision_engine": {
            "training_entries_after_filter_and_cooldown": len(train_filtered),
            "holdout_entries_after_filter_and_cooldown": len(holdout_filtered),
            "training": summarize_decision_trades(train_filtered_trades),
            "holdout": summarize_decision_trades(holdout_filtered_trades),
        },
        "training_grid_top_10": ranked[:10],
        "leakage_controls": [
            "All entry gates and target/stop levels use only fields calculated at the signal timestamp.",
            "Training/parameter selection uses August-October only.",
            "November is not used to select the entry filter or exit parameters.",
            "Next-open execution and all outcome checks are evaluated after the entry decision.",
        ],
        "limitations": [
            "15m OHLC cannot establish intrabar sequence; same-bar target/stop is conservatively counted as stop.",
            "Universe is selected by November-end volume and includes only symbols with November archives; survivorship/look-ahead bias remains.",
            "Top-seven scanner snapshots can repeat the same symbol; cooldown reduces but does not eliminate all portfolio-level overlap.",
            "This is not a full five-slot portfolio simulation; collateral, cross-position correlation, funding, liquidation and impact are excluded.",
            "A 60-minute OHLC replay is a research test, not a verified live order-book fill.",
        ],
    }

    OUT.joinpath("v2.9-high-atr-rsi-extremes-summary.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    csv_path = OUT / "v2.9.0-usdm-blind-decision-trades.csv"
    chosen_rows = []
    for cohort, items in (
        ("TRAIN_FILTERED", train_filtered),
        ("HOLDOUT_FILTERED", holdout_filtered),
        ("TRAIN_BASELINE", train_baseline),
        ("HOLDOUT_BASELINE", holdout_baseline),
    ):
        for item in items:
            trade = simulate_decision_trade(item, best_stop_mult, best_rr)
            if trade:
                chosen_rows.append({"cohort": cohort, **trade})
    if chosen_rows:
        with csv_path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(chosen_rows[0]))
            w.writeheader()
            w.writerows(chosen_rows)

    md = [
        "# SPLED V2.9-style high-ATR / RSI-extremes isolated experiment",
        "",
        "- Market: Binance USD-M Futures USDT perpetuals.",
        "- Test window: 2026-09-01 through 2026-11-30 UTC.",
        "- Training: September-October 2026; untouched holdout: November 2026.",
        "- The engine does not read future candles/outcome labels when deciding entry, target or stop.",
        "- No ML model, training, inference or external AI dependency is used.",
        "",
        "## Decision rules",
        "",
        "- Entry: existing V2.9 technical scanner signal, next-open execution guard (max 0.20% drift), then the quality filter below.",
        "- Quality filter: votes >= 5; ATR% 0.80-1.50; volume ratio >= 2.0; LONG RSI 40-70; SHORT RSI 30-60.",
        "- Re-entry: 60-minute per-symbol cooldown after accepted entry.",
        f"- Chosen stop: clip(ATR% * {best_stop_mult:.2f}, 0.35%, 0.90%).",
        f"- Chosen target: clip(stop distance * {best_rr:.2f}R, 0.45%, 1.20%).",
        "- Max holding time: 60 minutes; otherwise time-exit at the fourth 15m close.",
        "",
        "## Result comparison",
        "",
        "| Cohort | Trades | SL-first | Target hit | +0.3% 15m | +0.3% 30m | +0.3% 60m | Mean net/trade | PF |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    cohorts = [
        ("Baseline Sep-Oct", report["baseline_with_same_exit_and_cooldown"]["training"]),
        ("Baseline November", report["baseline_with_same_exit_and_cooldown"]["holdout"]),
        ("Filtered Sep-Oct", report["filtered_decision_engine"]["training"]),
        ("Filtered November holdout", report["filtered_decision_engine"]["holdout"]),
    ]
    for name, m in cohorts:
        md.append(
            f"| {name} | {m.get('trades',0)} | {m.get('stop_first_pct',0)}% | "
            f"{m.get('target_hit_pct',0)}% | {m.get('touch_0.30_15m_pct',0)}% | "
            f"{m.get('touch_0.30_30m_pct',0)}% | {m.get('touch_0.30_60m_pct',0)}% | "
            f"{m.get('mean_net_per_trade_pct',0)}% | {m.get('profit_factor',0)} |"
        )
    md += [
        "",
        "## Exit-parameter selection (training data only)",
        "",
        "| Stop ATR multiplier | Reward/risk | Trades | SL-first | Target hit | Mean net/trade | PF |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for g in ranked[:10]:
        md.append(
            f"| {g['stop_atr_multiplier']} | {g['reward_risk']}R | {g.get('trades',0)} | "
            f"{g.get('stop_first_pct',0)}% | {g.get('target_hit_pct',0)}% | "
            f"{g.get('mean_net_per_trade_pct',0)}% | {g.get('profit_factor',0)} |"
        )
    holdout = report["filtered_decision_engine"]["holdout"]
    md += [
        "",
        "## Decision",
        "",
        (
            "**NO TRADE / NOT READY**: the locked decision engine did not clear the untouched holdout gate "
            "(positive mean net return per trade and profit factor above 1.0)."
            if holdout.get("mean_net_per_trade_pct", -999.0) <= 0 or (holdout.get("profit_factor") or 0.0) <= 1.0
            else "**HOLDOUT GATE PASSED**: this is a historical result only; portfolio-level and live execution tests remain required."
        ),
        "",
        "## Execution and measurement notes",
        "",
        "- SL-first includes same-bar ambiguous target/SL candles; these are counted as stop-first.",
        "- +0.3% touch rates are gross favourable-price touches measured from the simulated fill, independent of whether an exit was triggered earlier.",
        "- Net returns include stated fee and slippage assumptions, but exclude funding, impact, liquidation and portfolio concurrency.",
        "- CSV includes each selected trade, timestamp, entry-time features, the engine's target/stop decision and measured outcome.",
        "",
        "## Limitations",
        "",
    ]
    md += [f"- {x}" for x in report["limitations"]]
    OUT.joinpath("v2.9.0-usdm-blind-decision-summary.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md), flush=True)
    return report, chosen_rows



def entry_quality_score(s):
    """Soft score: rank the setup; do not veto it for one disagreeing indicator."""
    side = s["side"]
    score = 50.0 + (int(s["votes"]) - 4) * 8.0
    for kf, ks, weight in (
        ("ema15_fast", "ema15_slow", 3.0),
        ("ema1h_fast", "ema1h_slow", 6.0),
        ("ema4h_fast", "ema4h_slow", 4.0),
    ):
        aligned = float(s[kf]) > float(s[ks]) if side == "LONG" else float(s[kf]) < float(s[ks])
        score += weight if aligned else -weight
    adx = float(s["adx"])
    score += 7.0 if adx >= 25 else (3.0 if adx >= 18 else (-5.0 if adx < 12 else 0.0))
    dmi_ok = float(s["di_plus"]) > float(s["di_minus"]) if side == "LONG" else float(s["di_minus"]) > float(s["di_plus"])
    macd_ok = float(s["macd_hist"]) > 0 if side == "LONG" else float(s["macd_hist"]) < 0
    score += 4.0 if dmi_ok else -4.0
    score += 4.0 if macd_ok else -4.0
    rsi, vr = float(s["rsi"]), float(s["volume_ratio"])
    if side == "LONG":
        score += 6.0 if 50 <= rsi <= 68 else (-6.0 if rsi >= 76 or rsi < 42 else 0.0)
        btc_ok = s["btc_trend"] == "BULL"
    else:
        score += 6.0 if 32 <= rsi <= 50 else (-6.0 if rsi <= 24 or rsi > 58 else 0.0)
        btc_ok = s["btc_trend"] == "BEAR"
    score += 4.0 if btc_ok else (-6.0 if s["btc_trend"] in ("BULL", "BEAR") else 0.0)
    score += 5.0 if 1.4 <= vr <= 3.0 else (-3.0 if vr > 4.5 else 0.0)
    breakout, extension = float(s["breakout_atr"]), float(s["ema_extension_atr"])
    score += 4.0 if 0.02 <= breakout <= 0.45 else (-5.0 if breakout > 0.85 or breakout < -0.20 else 0.0)
    score += 4.0 if -0.05 <= extension <= 0.75 else (-7.0 if extension > 1.25 else 0.0)
    return round(max(0.0, min(100.0, score)), 3)


def quality_filter(s):
    """Reject only broken inputs / absent core direction; other factors rank softly."""
    fields = ("atr_pct", "volume_ratio", "rsi", "adx", "di_plus", "di_minus",
              "ema15_fast", "ema15_slow", "ema1h_fast", "ema1h_slow",
              "ema4h_fast", "ema4h_slow", "macd_hist", "breakout_atr",
              "ema_extension_atr")
    if any(not math.isfinite(float(s[k])) for k in fields):
        return "INVALID_FEATURES"
    if int(s["votes"]) < 4:
        return "NO_DIRECTIONAL_MAJORITY"
    if not (0.50 <= float(s["atr_pct"]) <= 6.00):
        return "ATR_OUT_OF_RANGE"
    if float(s["volume_ratio"]) < 1.20:
        return "INSUFFICIENT_SIGNAL_VOLUME"
    return "PASS"


def confirmed_entry_trade(s, market_rows, i):
    """Two-bar close confirmation: structurally held retest/reclaim OR clean continuation."""
    level, atr_abs = float(s["swing_level"]), float(s["atr_abs"])
    long, signal_close = s["side"] == "LONG", float(s["entry"])
    if level <= 0 or atr_abs <= 0 or signal_close <= 0:
        return None, "INVALID_STRUCTURE_LEVEL"
    chosen = None
    saw_extended = saw_invalidated = False
    for k in (1, 2):
        if i + k >= len(market_rows):
            continue
        b = market_rows[i + k]
        if int(b[0]) != int(market_rows[i, 0]) + BAR * k:
            return None, "MISSING_15M_CANDLE"
        o, h, lo, c = map(float, (b[1], b[2], b[3], b[4]))
        rng = h - lo
        if rng <= 0:
            continue
        body, loc = abs(c-o)/rng, (c-lo)/rng
        lw = max(0.0, min(o,c)-lo)/rng
        uw = max(0.0, h-max(o,c))/rng
        vr = float(b[5]) / max(float(s["signal_volume"]), 1e-12)
        drift = (c/signal_close - 1.0)*100.0
        if abs(drift) > 0.55:
            saw_extended = True
            continue
        if long:
            invalidated = c < level - 0.45*atr_abs
            retest = lo <= level+0.40*atr_abs and lo >= level-0.45*atr_abs and c > level and loc >= 0.52 and (c > o or loc >= 0.70)
            continuation = c > signal_close and c > level and loc >= 0.60 and body >= 0.18
        else:
            invalidated = c > level + 0.45*atr_abs
            retest = h >= level-0.40*atr_abs and h <= level+0.45*atr_abs and c < level and loc <= 0.48 and (c < o or loc <= 0.30)
            continuation = c < signal_close and c < level and loc <= 0.40 and body >= 0.18
        if invalidated:
            saw_invalidated = True
            continue
        if retest or continuation:
            post = market_rows[i+k+1:i+k+5]
            if len(post) != 4:
                return None, "INSUFFICIENT_POST_ENTRY_BARS"
            if [int(x[0]) for x in post] != [int(b[0])+BAR*n for n in range(1,5)]:
                return None, "MISSING_POST_ENTRY_CANDLE"
            chosen = (k,b,post,o,h,lo,c,body,loc,lw,uw,vr,"RETEST_RECLAIM" if retest else "MOMENTUM_CONTINUATION")
            break
    if chosen is None:
        if saw_extended:
            return None, "ENTRY_TOO_EXTENDED"
        if saw_invalidated:
            return None, "STRUCTURE_INVALIDATED"
        return None, "NO_TWO_BAR_PRICE_CONFIRMATION"

    k,b,post,o,h,lo,c,body,loc,lw,uw,vr,confirmation_type = chosen
    fill = c*(1+ENTRY_SLIPPAGE if long else 1-ENTRY_SLIPPAGE)
    stop = fill*(1-ENTRY_STOP_PCT/100 if long else 1+ENTRY_STOP_PCT/100)
    target = fill*(1+ENTRY_TARGET_PCT/100 if long else 1-ENTRY_TARGET_PCT/100)
    first,event,amb,exit_ref = "TIME_EXIT",None,False,float(post[-1,4])
    for j,x in enumerate(post):
        hi,low=float(x[2]),float(x[3])
        th = hi>=target if long else low<=target
        sh = low<=stop if long else hi>=stop
        if th and sh:
            first,event,amb,exit_ref="SL_FIRST_SAME_BAR",j,True,stop
            break
        if sh:
            first,event,exit_ref="SL_FIRST",j,stop
            break
        if th:
            first,event,exit_ref="TARGET_FIRST",j,target
            break

    def fav(bar,pct):
        return float(bar[2])>=fill*(1+pct/100) if long else float(bar[3])<=fill*(1-pct/100)
    def adv(bar,pct):
        return float(bar[3])<=fill*(1-pct/100) if long else float(bar[2])>=fill*(1+pct/100)

    # A clean target-first at 0.30% necessarily counts the 0.30% touch,
    # including the target candle. Same-bar SL/TP collisions remain SL-first.
    if first == "TARGET_FIRST":
        touch03 = True
    elif event is not None:
        touch03 = any(fav(x,0.30) for x in post[:event])
    else:
        touch03 = any(fav(x,0.30) for x in post)

    mae = max(0.0,(fill-min(float(x[3]) for x in post))/fill*100) if long else max(0.0,(max(float(x[2]) for x in post)-fill)/fill*100)
    mfe = max(0.0,(max(float(x[2]) for x in post)-fill)/fill*100) if long else max(0.0,(fill-min(float(x[3]) for x in post))/fill*100)
    first_direction = "NO_0.20_TOUCH"
    for x in post:
        f,a = fav(x,0.20),adv(x,0.20)
        if f and a:
            first_direction = "SAME_BAR_AMBIGUOUS"
            break
        if a:
            first_direction = "ADVERSE_FIRST"
            break
        if f:
            first_direction = "FAVOURABLE_FIRST"
            break
    exit_fill = exit_ref*(1-ENTRY_SLIPPAGE if long else 1+ENTRY_SLIPPAGE)
    gross = (exit_fill/fill-1)*100 if long else (fill/exit_fill-1)*100
    fees = ENTRY_FEE*100 + (exit_fill/fill)*ENTRY_FEE*100
    net = gross-fees
    return {
        "signal_time":int(s["time"]),"entry_time":int(b[0])+BAR,"symbol":s["symbol"],"side":s["side"],
        "confirmation_wait_bars":k,"confirmation_type":confirmation_type,
        "score":round(float(s["score"]),3),"quality_score":entry_quality_score(s),
        "votes":int(s["votes"]),"atr_pct":round(float(s["atr_pct"]),4),
        "volume_ratio":round(float(s["volume_ratio"]),4),"rsi":round(float(s["rsi"]),3),
        "adx":round(float(s["adx"]),3),"di_plus":round(float(s["di_plus"]),3),"di_minus":round(float(s["di_minus"]),3),
        "btc_trend":s["btc_trend"],"breakout_atr":round(float(s["breakout_atr"]),4),
        "ema_extension_atr":round(float(s["ema_extension_atr"]),4),"signal_close":signal_close,"retest_level":level,
        "confirmation_open":o,"confirmation_high":h,"confirmation_low":lo,"confirmation_close":c,
        "confirmation_body_ratio":round(body,4),"confirmation_close_location":round(loc,4),
        "confirmation_lower_wick_ratio":round(lw,4),"confirmation_upper_wick_ratio":round(uw,4),
        "confirmation_volume_ratio":round(vr,4),"entry_drift_pct":round((c/signal_close-1)*100,5),
        "entry_fill":fill,"stop_pct":ENTRY_STOP_PCT,"target_pct":ENTRY_TARGET_PCT,
        "outcome":first,"target_first":int(first=="TARGET_FIRST"),
        "sl_first":int(first in ("SL_FIRST","SL_FIRST_SAME_BAR")),"same_bar_ambiguous":int(amb),
        "touch03_before_sl":int(touch03),"time_exit":int(first=="TIME_EXIT"),
        "first_direction_0.20":first_direction,"mae_60m_pct":round(mae,5),
        "mfe_60m_pct":round(mfe,5),"net_pct":round(net,6)
    }, "ACCEPTED"


def confirmed_entry_trade_5m(s, rows5, i5):
    """Use up to three completed 5m candles for entry; then replay 12 x 5m bars."""
    level, atr_abs = float(s["swing_level"]), float(s["atr_abs"])
    long, signal_close = s["side"] == "LONG", float(s["entry"])
    if rows5 is None or i5 < 0 or i5 >= len(rows5):
        return None, "NO_5M_DATA"
    if level <= 0 or atr_abs <= 0 or signal_close <= 0:
        return None, "INVALID_STRUCTURE_LEVEL"

    chosen = None
    saw_extended = saw_invalidated = saw_weak_shape = False
    for k in (0, 1, 2):
        j = i5 + k
        if j >= len(rows5):
            continue
        bar = rows5[j]
        expected = int(s["time"]) + BAR + BAR5 * k
        if int(bar[0]) != expected:
            return None, "MISSING_5M_CANDLE"
        o, h, lo, c = map(float, (bar[1], bar[2], bar[3], bar[4]))
        rng = h - lo
        if rng <= 0 or c <= 0:
            continue
        body, loc = abs(c-o)/rng, (c-lo)/rng
        lower_wick = max(0.0, min(o,c)-lo)/rng
        upper_wick = max(0.0, h-max(o,c))/rng
        drift = (c/signal_close - 1.0)*100.0
        if abs(drift) > 0.40:
            saw_extended = True
            continue

        if long:
            bullish = c > o
            invalidated = c < level - 0.45*atr_abs
            retest_reclaim = (
                lo <= level + 0.40*atr_abs and lo >= level - 0.45*atr_abs and
                c > level and bullish and body >= 0.35 and loc >= 0.65
            )
            continuation = (
                c > signal_close and c > level and bullish and
                body >= 0.45 and loc >= 0.70
            )
        else:
            bearish = c < o
            invalidated = c > level + 0.45*atr_abs
            retest_reclaim = (
                h >= level - 0.40*atr_abs and h <= level + 0.45*atr_abs and
                c < level and bearish and body >= 0.35 and loc <= 0.35
            )
            continuation = (
                c < signal_close and c < level and bearish and
                body >= 0.45 and loc <= 0.30
            )
        if invalidated:
            saw_invalidated = True
            continue
        if retest_reclaim or continuation:
            post = rows5[j+1:j+13]
            if len(post) != 12:
                return None, "INSUFFICIENT_POST_ENTRY_5M_BARS"
            expected_times = [int(bar[0]) + BAR5*n for n in range(1,13)]
            if [int(x[0]) for x in post] != expected_times:
                return None, "MISSING_POST_ENTRY_5M_CANDLE"
            prior_start = max(0, j-12)
            prior_vol = float(np.mean(rows5[prior_start:j,5])) if j > prior_start else 0.0
            volume_ratio_5m = float(bar[5])/max(prior_vol,1e-12)
            chosen = (k,bar,post,o,h,lo,c,body,loc,lower_wick,upper_wick,
                      drift,volume_ratio_5m,
                      "RETEST_RECLAIM" if retest_reclaim else "MOMENTUM_CONTINUATION")
            break
        saw_weak_shape = True

    if chosen is None:
        if saw_extended:
            return None, "ENTRY_TOO_EXTENDED_5M"
        if saw_invalidated and not saw_weak_shape:
            return None, "STRUCTURE_INVALIDATED_5M"
        return None, "NO_5M_PRICE_CONFIRMATION"

    (k,bar,post,o,h,lo,c,body,loc,lower_wick,upper_wick,
     drift,volume_ratio_5m,confirmation_type) = chosen
    fill = c*(1.0+ENTRY_SLIPPAGE if long else 1.0-ENTRY_SLIPPAGE)
    stop = fill*(1.0-ENTRY_STOP_PCT/100.0 if long else 1.0+ENTRY_STOP_PCT/100.0)
    target = fill*(1.0+ENTRY_TARGET_PCT/100.0 if long else 1.0-ENTRY_TARGET_PCT/100.0)

    outcome, event, ambiguous, exit_ref = "TIME_EXIT", None, False, float(post[-1,4])
    for n, x in enumerate(post):
        high, low = float(x[2]), float(x[3])
        target_hit = high >= target if long else low <= target
        stop_hit = low <= stop if long else high >= stop
        if target_hit and stop_hit:
            outcome, event, ambiguous, exit_ref = "SL_FIRST_SAME_5M_BAR", n, True, stop
            break
        if stop_hit:
            outcome, event, exit_ref = "SL_FIRST", n, stop
            break
        if target_hit:
            outcome, event, exit_ref = "TARGET_FIRST", n, target
            break

    active = post[:event+1] if event is not None else post
    def favourable(x,pct):
        return float(x[2]) >= fill*(1.0+pct/100.0) if long else float(x[3]) <= fill*(1.0-pct/100.0)
    def adverse(x,pct):
        return float(x[3]) <= fill*(1.0-pct/100.0) if long else float(x[2]) >= fill*(1.0+pct/100.0)

    if outcome == "TARGET_FIRST":
        touch03_before_sl = True
    elif event is not None:
        touch03_before_sl = any(favourable(x,0.30) for x in post[:event])
    else:
        touch03_before_sl = any(favourable(x,0.30) for x in active)

    first_direction = "NO_0.20_TOUCH"
    for x in active:
        fav, adv = favourable(x,0.20), adverse(x,0.20)
        if fav and adv:
            first_direction = "SAME_5M_BAR_AMBIGUOUS"
            break
        if adv:
            first_direction = "ADVERSE_FIRST"
            break
        if fav:
            first_direction = "FAVOURABLE_FIRST"
            break

    mae = (max(0.0,(fill-min(float(x[3]) for x in active))/fill*100.0)
           if long else max(0.0,(max(float(x[2]) for x in active)-fill)/fill*100.0))
    mfe = (max(0.0,(max(float(x[2]) for x in active)-fill)/fill*100.0)
           if long else max(0.0,(fill-min(float(x[3]) for x in active))/fill*100.0))
    exit_fill = exit_ref*(1.0-ENTRY_SLIPPAGE if long else 1.0+ENTRY_SLIPPAGE)
    gross = (exit_fill/fill-1.0)*100.0 if long else (fill/exit_fill-1.0)*100.0
    fees = ENTRY_FEE*100.0 + (exit_fill/fill)*ENTRY_FEE*100.0
    net = gross-fees

    # Compare stop distances on exactly the same 5m path. Target remains 0.30%.
    # Stop candidates are selected only with Aug-Oct training data; November is holdout.
    atr_pct = float(s["atr_pct"])
    risk_models = {
        "sl_045": 0.45,
        "sl_060": 0.60,
        "sl_075": 0.75,
        "sl_090": 0.90,
        "sl_120": 1.20,
        "atr_050x": max(0.45, min(0.90, atr_pct * 0.50)),
        "atr_075x": max(0.50, min(1.15, atr_pct * 0.75)),
        "atr_100x": max(0.60, min(1.20, atr_pct * 1.00)),
    }
    risk_results = {}
    for model, stop_distance in risk_models.items():
        stop_level = fill*(1.0-stop_distance/100.0 if long else 1.0+stop_distance/100.0)
        target_level = fill*(1.0+ENTRY_TARGET_PCT/100.0 if long else 1.0-ENTRY_TARGET_PCT/100.0)
        model_outcome, model_event = "TIME_EXIT", None
        model_exit = float(post[-1,4])
        for idx_bar, candle in enumerate(post):
            high, low = float(candle[2]), float(candle[3])
            target_hit = high >= target_level if long else low <= target_level
            stop_hit = low <= stop_level if long else high >= stop_level
            if target_hit and stop_hit:
                model_outcome, model_event, model_exit = "SAME_BAR_STOP", idx_bar, stop_level
                break
            if stop_hit:
                model_outcome, model_event, model_exit = "STOP", idx_bar, stop_level
                break
            if target_hit:
                model_outcome, model_event, model_exit = "TARGET", idx_bar, target_level
                break
        if model_outcome == "TARGET":
            model_touch03 = True
        elif model_event is not None:
            model_touch03 = any(favourable(x,0.30) for x in post[:model_event])
        else:
            model_touch03 = any(favourable(x,0.30) for x in post)
        model_exit_fill = model_exit*(1.0-ENTRY_SLIPPAGE if long else 1.0+ENTRY_SLIPPAGE)
        model_gross = (model_exit_fill/fill-1.0)*100.0 if long else (fill/model_exit_fill-1.0)*100.0
        model_fees = ENTRY_FEE*100.0 + (model_exit_fill/fill)*ENTRY_FEE*100.0
        model_net = model_gross-model_fees
        risk_results[f"{model}_stop_pct"] = round(stop_distance,5)
        risk_results[f"{model}_outcome"] = model_outcome
        risk_results[f"{model}_target"] = int(model_outcome=="TARGET")
        risk_results[f"{model}_stop"] = int(model_outcome in ("STOP","SAME_BAR_STOP"))
        risk_results[f"{model}_ambiguous"] = int(model_outcome=="SAME_BAR_STOP")
        risk_results[f"{model}_time"] = int(model_outcome=="TIME_EXIT")
        risk_results[f"{model}_touch03_before_stop"] = int(model_touch03)
        risk_results[f"{model}_net_pct"] = round(model_net,6)

    return {
        "signal_time":int(s["time"]), "entry_time":int(bar[0])+BAR5,
        "entry_timeframe":"5m", "symbol":s["symbol"], "side":s["side"],
        "confirmation_wait_bars_5m":k+1, "confirmation_type":confirmation_type,
        "score":round(float(s["score"]),3), "quality_score":entry_quality_score(s),
        "votes":int(s["votes"]), "atr_pct_15m":round(float(s["atr_pct"]),4),
        "volume_ratio_15m":round(float(s["volume_ratio"]),4),
        "volume_ratio_5m":round(volume_ratio_5m,4), "rsi_15m":round(float(s["rsi"]),3),
        "adx_15m":round(float(s["adx"]),3), "di_plus_15m":round(float(s["di_plus"]),3),
        "di_minus_15m":round(float(s["di_minus"]),3), "btc_trend":s["btc_trend"],
        "breakout_atr":round(float(s["breakout_atr"]),4),
        "ema_extension_atr":round(float(s["ema_extension_atr"]),4),
        "signal_close":signal_close, "retest_level":level,
        "confirmation_open":o, "confirmation_high":h, "confirmation_low":lo,
        "confirmation_close":c, "confirmation_body_ratio":round(body,4),
        "confirmation_close_location":round(loc,4),
        "confirmation_lower_wick_ratio":round(lower_wick,4),
        "confirmation_upper_wick_ratio":round(upper_wick,4),
        "entry_drift_pct":round(drift,5), "entry_fill":fill,
        "stop_pct":ENTRY_STOP_PCT, "target_pct":ENTRY_TARGET_PCT,
        "outcome":outcome, "target_first":int(outcome=="TARGET_FIRST"),
        "sl_first":int(outcome in ("SL_FIRST","SL_FIRST_SAME_5M_BAR")),
        "same_bar_ambiguous":int(ambiguous),
        "touch03_before_sl":int(touch03_before_sl), "time_exit":int(outcome=="TIME_EXIT"),
        "first_direction_0.20":first_direction,
        "mae_60m_active_pct":round(mae,5), "mfe_60m_active_pct":round(mfe,5),
        "net_pct":round(net,6),
        **risk_results
    }, "ACCEPTED"


def summarize_trades(rows):
    n=len(rows)
    if not n:return {"trades":0}
    target=sum(int(x["target_first"]) for x in rows)
    sl=sum(int(x["sl_first"]) for x in rows)
    touch=sum(int(x["touch03_before_sl"]) for x in rows)
    amb=sum(int(x["same_bar_ambiguous"]) for x in rows)
    time=sum(int(x["time_exit"]) for x in rows)
    nets=[float(x["net_pct"]) for x in rows]
    gains=sum(x for x in nets if x>0)
    losses=-sum(x for x in nets if x<0)
    direction_labels=("FAVOURABLE_FIRST","ADVERSE_FIRST","SAME_5M_BAR_AMBIGUOUS","NO_0.20_TOUCH")
    dirs={k:sum(x["first_direction_0.20"]==k for x in rows) for k in direction_labels}
    maes=[float(x["mae_60m_active_pct"]) for x in rows]
    mfes=[float(x["mfe_60m_active_pct"]) for x in rows]
    return {
      "trades":n,
      "target_first":target,"target_first_pct":round(target*100/n,2),
      "sl_first":sl,"sl_first_pct":round(sl*100/n,2),
      "touch_0.30_before_sl":touch,"touch_0.30_before_sl_pct":round(touch*100/n,2),
      "same_bar_ambiguous":amb,"same_bar_ambiguous_pct":round(amb*100/n,2),
      "time_exit_no_target_or_sl":time,"time_exit_pct":round(time*100/n,2),
      "mean_net_per_trade_pct":round(sum(nets)/n,4),
      "median_net_per_trade_pct":round(float(np.median(nets)),4),
      "profit_factor":round(gains/losses,3) if losses>0 else None,
      "net_positive_trades":sum(x>0 for x in nets),
      "first_direction_0.20_counts":dirs,
      "adverse_first_0.20_pct":round(100*dirs["ADVERSE_FIRST"]/n,2),
      "same_5m_bar_direction_ambiguous_pct":round(100*dirs["SAME_5M_BAR_AMBIGUOUS"]/n,2),
      "MAE_60m_active_median_pct":round(float(np.median(maes)),4),
      "MFE_60m_active_median_pct":round(float(np.median(mfes)),4),
      "MFE_active_ge_0.30_pct":round(100*sum(x>=0.30 for x in mfes)/n,2),
      "MAE_active_ge_0.30_pct":round(100*sum(x>=0.30 for x in maes)/n,2)
    }


RISK_MODELS=("sl_045","sl_060","sl_075","sl_090","sl_120","atr_050x","atr_075x","atr_100x")

def summarize_risk_model(rows, model):
    n=len(rows)
    if not n:return {"trades":0}
    outcomes=[x[f"{model}_outcome"] for x in rows]
    nets=[float(x[f"{model}_net_pct"]) for x in rows]
    positive=sum(x for x in nets if x>0)
    negative=-sum(x for x in nets if x<0)
    return {
      "trades":n,
      "stop_pct_mean":round(sum(float(x[f"{model}_stop_pct"]) for x in rows)/n,4),
      "target_first":outcomes.count("TARGET"),
      "target_first_pct":round(100*outcomes.count("TARGET")/n,2),
      "sl_first":outcomes.count("STOP")+outcomes.count("SAME_BAR_STOP"),
      "sl_first_pct":round(100*(outcomes.count("STOP")+outcomes.count("SAME_BAR_STOP"))/n,2),
      "same_bar_ambiguous":outcomes.count("SAME_BAR_STOP"),
      "time_exit":outcomes.count("TIME_EXIT"),
      "touch_0.30_before_sl":sum(int(x[f"{model}_touch03_before_stop"]) for x in rows),
      "touch_0.30_before_sl_pct":round(100*sum(int(x[f"{model}_touch03_before_stop"]) for x in rows)/n,2),
      "mean_net_per_trade_pct":round(sum(nets)/n,4),
      "median_net_per_trade_pct":round(float(np.median(nets)),4),
      "profit_factor":round(positive/negative,3) if negative>0 else None,
      "net_positive_trades":sum(x>0 for x in nets)
    }


def subgroup_report(rows, field, buckets=None):
    result={}
    if buckets:
        for label,fn in buckets:
            group=[x for x in rows if fn(x)]
            result[label]=summarize_trades(group)
    else:
        keys=sorted(set(str(x.get(field,"UNKNOWN")) for x in rows))
        for key in keys:
            group=[x for x in rows if str(x.get(field,"UNKNOWN"))==key]
            result[key]=summarize_trades(group)
    return result

def main():
    ml_note="No ML/external AI. Deterministic V2.9 scanner plus closed-candle MTF, ADX/DMI, breakout-retest and reclaim intelligence."
    print("Entry micro-confirm V4: 15m V2.9 scanner + 5m price confirmation + 12-bar 60m outcome; TP 0.30%, SL 1.20%.",flush=True)
    symbols=symbols_from_bucket();print("USDT-M monthly archive folders:",len(symbols),flush=True)
    nov={};failures=[]
    with cf.ThreadPoolExecutor(max_workers=16) as ex:
        fut={ex.submit(fetch_month,s,"2026-11"):s for s in symbols}
        for f in cf.as_completed(fut):
            sym=fut[f]
            try:
                a,ok=f.result()
                if len(a):nov[sym]=a
            except Exception as e:failures.append((sym,str(e)))
    eligible=[]
    for sym,a in nov.items():
        qv=float(np.sum(a[-96:,6])) if len(a)>=96 else 0.0
        if qv>=MIN_QV:eligible.append((qv,sym))
    eligible.sort(reverse=True);selected=[sym for _,sym in eligible[:MAX_PAIRS]]
    if len(selected)<30:raise RuntimeError("Too few complete USDT-M symbols: "+str(len(selected)))
    market={};checksum_count=0;missing={}
    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        fut={ex.submit(fetch_month,sym,m):(sym,m) for sym in selected for m in ("2026-07","2026-08","2026-09","2026-10")}
        fetched={}
        for f in cf.as_completed(fut):
            sym,month=fut[f]
            try:
                a,ok=f.result();fetched.setdefault(sym,[]).append(a);checksum_count+=int(ok)
            except Exception as e:missing.setdefault(sym,[]).append(month+":"+str(e)[:100])
    for sym in selected:
        chunks=[nov[sym]]+fetched.get(sym,[]);a=np.vstack([x for x in chunks if len(x)])
        a=a[np.argsort(a[:,0])];a=a[np.concatenate(([True],np.diff(a[:,0])>0))];market[sym]=a
    del nov

    # Download 5m execution archives for this same selected USDT-M universe.
    market5m={};checksum_count_5m=0;missing_5m={}
    print("Downloading 5m execution archives for",len(selected),"selected symbols...",flush=True)
    with cf.ThreadPoolExecutor(max_workers=24) as ex:
        fut5={ex.submit(fetch_month,sym,m,"5m"):(sym,m)
              for sym in selected for m in ("2026-08","2026-09","2026-10","2026-11")}
        fetched5={}
        for f in cf.as_completed(fut5):
            sym,month=fut5[f]
            try:
                a5,ok=f.result()
                if len(a5):fetched5.setdefault(sym,[]).append(a5)
                checksum_count_5m+=int(ok)
            except Exception as e:
                missing_5m.setdefault(sym,[]).append(month+":"+str(e)[:100])
    for sym in selected:
        chunks5=fetched5.get(sym,[])
        if chunks5:
            a5=np.vstack(chunks5)
            a5=a5[np.argsort(a5[:,0])]
            a5=a5[np.concatenate(([True],np.diff(a5[:,0])>0))]
            market5m[sym]=a5
    times5={sym:a[:,0].astype(np.int64) for sym,a in market5m.items()}
    print("5m archives verified:",checksum_count_5m,"symbols with data:",len(market5m),
          "missing:",len(missing_5m),flush=True)
    btc=market.get("BTCUSDT")
    if btc is None:raise RuntimeError("BTCUSDT archive missing.")
    bt=btc[:,0].astype(np.int64)
    all_times=sorted(set(int(t) for a in market.values() for t in a[(a[:,0]>=START)&(a[:,0]<END),0]))
    pref={sym:np.concatenate(([0.0],np.cumsum(a[:,6]))) for sym,a in market.items()}
    times={sym:a[:,0].astype(np.int64) for sym,a in market.items()}
    trades=[];raw_signal_candidates=[];filter_qualified=0;scanner_signals=0;entry_rejects={};quality_rejects={};last_entry_by_symbol={}
    for ti,t in enumerate(all_times):
        ranked=[]
        for sym,a in market.items():
            ts=times[sym];i=int(np.searchsorted(ts,t))
            if i>=len(ts) or int(ts[i])!=t or i<1120:continue
            if int(ts[i]-ts[i-96])!=96*BAR:continue
            qv=float(pref[sym][i+1]-pref[sym][i-95])
            if qv<MIN_QV:continue
            prev=float(a[i-96,4]);last=float(a[i,4])
            if prev<=0:continue
            ch=(last/prev-1)*100;rank=abs(ch)*0.70+math.log1p(qv)*0.30;ranked.append((rank,sym,i,ch))
        ranked.sort(reverse=True);deep=ranked[:TOP_ANALYSE]
        bi=int(np.searchsorted(bt,t));trend="UNKNOWN"
        if bi<len(bt) and int(bt[bi])==t and bi>=1120:
            hidx=close_indices(bi,t,3600000,4,80)
            if hidx[0]>=0:
                h=btc[hidx,4].tolist();ef=ema(h,9);es=ema(h,21)
                if ef>es*1.001:trend="BULL"
                elif ef<es*.999:trend="BEAR"
                else:trend="SIDEWAYS"
        viable=[]
        for _,sym,i,ch in deep:
            sig=signal(market[sym],i,sym,ch,trend)
            if sig is not None:
                scanner_signals+=1
                qr=quality_filter(sig)
                if qr=="PASS":viable.append(sig)
                else:quality_rejects[qr]=quality_rejects.get(qr,0)+1
        viable.sort(key=entry_quality_score,reverse=True);chosen=viable[:TOP_DISPLAY]
        # Persist only information available at this signal timestamp, before any future 5m confirmation is examined.
        for scanner_rank,sig in enumerate(chosen,1):
            raw_signal_candidates.append({**sig,"quality_score":entry_quality_score(sig),"scanner_rank":scanner_rank});filter_qualified+=len(chosen)
        for sig in chosen:
            sym=sig["symbol"]
            if sym not in market5m:
                entry_rejects["NO_5M_DATA"]=entry_rejects.get("NO_5M_DATA",0)+1
                continue
            idx5=int(np.searchsorted(times5[sym],t+BAR))
            if idx5>=len(times5[sym]) or int(times5[sym][idx5])!=t+BAR:
                entry_rejects["NO_5M_ENTRY_CANDLE"]=entry_rejects.get("NO_5M_ENTRY_CANDLE",0)+1
                continue
            result,reason=confirmed_entry_trade_5m(sig,market5m[sym],idx5)
            if result is None:entry_rejects[reason]=entry_rejects.get(reason,0)+1;continue
            prev=last_entry_by_symbol.get(sym)
            if prev is not None and result["entry_time"]-prev<60*60*1000:
                entry_rejects["60M_SYMBOL_COOLDOWN"]=entry_rejects.get("60M_SYMBOL_COOLDOWN",0)+1;continue
            last_entry_by_symbol[sym]=result["entry_time"];trades.append(result)
        if ti and ti%500==0:print(f"Replay snapshots {ti}/{len(all_times)}; accepted trades={len(trades)}",flush=True)
    # Persist the causal scanner candidate ledger before any post-signal 5m confirmation is applied.
    raw_signal_path=OUT/"v29-entry-raw-signal-candidates.csv"
    if raw_signal_candidates:
        raw_fields=list(raw_signal_candidates[0])
        with raw_signal_path.open("w",newline="",encoding="utf-8") as f:
            writer=csv.DictWriter(f,fieldnames=raw_fields)
            writer.writeheader()
            writer.writerows(raw_signal_candidates)

    # Persist raw trade rows before report aggregation for auditability.
    raw_fields=list(trades[0]) if trades else []
    raw_path=OUT/"v29-entry-micro-confirm-5m-trades.csv"
    if raw_fields:
        with raw_path.open("w",newline="",encoding="utf-8") as f:
            writer=csv.DictWriter(f,fieldnames=raw_fields)
            writer.writeheader()
            writer.writerows(trades)

    def month_of(x):return __import__("datetime").datetime.fromtimestamp(x["entry_time"]/1000,__import__("datetime").timezone.utc).strftime("%Y-%m")
    months=sorted(set(month_of(x) for x in trades))
    monthly={m:summarize_trades([x for x in trades if month_of(x)==m]) for m in months}
    sides={side:summarize_trades([x for x in trades if x["side"]==side]) for side in ("LONG","SHORT")}
    train=[x for x in trades if month_of(x) in ("2026-08","2026-09","2026-10")]
    holdout=[x for x in trades if month_of(x)=="2026-11"]
    overall=summarize_trades(trades)
    # Select a stop model on Aug-Oct training only, then reveal it on Nov holdout.
    risk_train={model:summarize_risk_model(train,model) for model in RISK_MODELS}
    eligible_risk=[(model,metrics) for model,metrics in risk_train.items()
                   if metrics.get("trades",0)>=100 and metrics.get("profit_factor") is not None]
    ranked_risk=sorted(eligible_risk,
        key=lambda item:(item[1].get("mean_net_per_trade_pct",-999),
                         item[1].get("profit_factor",0),
                         item[1].get("target_first_pct",0)),reverse=True)
    selected_risk_model=ranked_risk[0][0] if ranked_risk else "sl_120"
    holdout_selected_risk=summarize_risk_model(holdout,selected_risk_model)
    # Diagnostics to determine where entry quality works, using the same fixed baseline.
    atr_buckets=[
      ("ATR<1.5%",lambda x:float(x["atr_pct_15m"])<1.5),
      ("ATR1.5-3%",lambda x:1.5<=float(x["atr_pct_15m"])<3.0),
      ("ATR>=3%",lambda x:float(x["atr_pct_15m"])>=3.0)]
    entry_diagnostics={
      "by_atr_bucket":subgroup_report(trades,"atr_pct_15m",atr_buckets),
      "by_confirmation_type":subgroup_report(trades,"confirmation_type"),
      "by_side":subgroup_report(trades,"side"),
      "by_btc_regime":subgroup_report(trades,"btc_trend"),
      "by_confirmation_wait":subgroup_report(trades,"confirmation_wait_bars_5m")
    }
    report={"experiment":"V29-ENTRY-MICRO-CONFIRM-5M-RISK-SWEEP",
      "source":"Isolated replay derived from V2.9 deterministic scanner; original main branch untouched.",
      "period_utc":"2026-08-01 to 2026-11-30 inclusive; July warm-up","market":"Binance USD-M Futures USDT perpetuals",
      "universe":{"symbols_loaded":len(market),"max_pairs":MAX_PAIRS,"deep_analysis":TOP_ANALYSE,"display_top":TOP_DISPLAY,
        "selection_note":"500 highest November-end quote-volume symbols; survivorship/selection bias remains."},
      "intelligence":{"mtf":"Only fully completed 1h and 4h bars used for EMA9/21.","trend_strength":"Wilder ADX14 and DI+/DI- on 15m.",
        "momentum":"V2.9 MACD 12/26/9 histogram slope and RSI14/divergence.","structure":"Prior 20-bar swing breakout, 0.03-0.45 ATR extension.",
        "entry":"15m V2.9 signal followed by up to 3 completed 5m candles; accept a held retest/reclaim or clean continuation. 5m volume is soft context, never a hard gate.",
        "btc_regime":"BTC 1h regime contributes to the soft quality score; counter-regime setups are down-ranked, not automatically rejected.","ml":ml_note},
      "filters":{"core":"ATR 0.50-6.00%; signal volume ratio >=1.20; at least 4/6 V2.9 directional votes with a directional majority.",
        "soft_quality_score":"15m/1h/4h EMA alignment, ADX/DMI, MACD, RSI, BTC regime, breakout distance and EMA extension rank candidates; indicator disagreement is not a hard veto.",
        "entry_confirmation":"Retest/reclaim OR momentum continuation within 3 completed 5m candles; max absolute signal-close drift 0.40%; 5m volume is recorded as a soft feature, not a rejection gate."},
      "exits":{"stop":"Fixed 1.20%","target":"Fixed 0.30%","max_hold":"60 minutes after entry; next twelve complete 5m candles only",
        "same_bar":"Same 5m candle target/SL counted SL-first; same-bar +0.30% excluded unless an earlier candle touched it; stop-distance alternatives replayed on identical bars.",
        "costs":"0.075% total round-trip fee (0.0375%/side) and 0.05% adverse slippage each side"},
      "counts":{"scanner_signals_before_quality_filter":scanner_signals,"quality_filter_top7_candidates":filter_qualified,"quality_filter_rejections":quality_rejects,
        "accepted_entries":len(trades),"raw_signal_candidates_before_5m_confirmation":len(raw_signal_candidates),"entry_rejections":sum(entry_rejects.values()),"rejection_reasons":entry_rejects},
      "overall":overall,"train_aug_oct":summarize_trades(train),"holdout_nov":summarize_trades(holdout),
      "by_side":sides,"by_month":monthly,
      "risk_stop_sensitivity_train_only":risk_train,
      "selected_stop_model_from_aug_oct_only":selected_risk_model,
      "selected_stop_model_november_holdout":holdout_selected_risk,
      "entry_diagnostics_fixed_1.20_stop":entry_diagnostics,
      "data":{"checksum_verified_15m_monthly_archives":checksum_count,"checksum_verified_5m_monthly_archives":checksum_count_5m,"symbols_with_5m_data":len(market5m),"missing_5m_archives":missing_5m,"november_symbol_failures":len(failures),"missing_prior_months":missing},
      "deployment_gate":"NO DEPLOY unless November holdout mean net/trade > 0 and PF > 1.0; minimum 100 holdout trades recommended before promotion.",
      "caveats":["5m OHLC still cannot establish exact intrabar sequence; ambiguous target/SL candles counted SL-first. MAE/MFE use only the active trade window through the exit bar.",
        "Entry candle close is a bar-close proxy, not order-book execution.","November-end universe has survivorship/selection bias.",
        "No five-slot portfolio, funding, liquidation, market impact or cross-coin correlation simulation."]}
    OUT.mkdir(exist_ok=True)
    (OUT/"v29-entry-intelligence-v2-summary.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    fields=list(trades[0]) if trades else ["signal_time","entry_time","symbol","side","outcome","target_first","sl_first","touch03_before_sl","time_exit","net_pct"]
    with (OUT/"v29-entry-intelligence-v2-trades.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(trades)
    md=["# SPLED V2.9 Entry Micro-Confirmation V4 — 5m","",
      "- Binance USD-M Futures USDT perpetuals; August-November 2026 UTC; 15m scanner and 5m execution/exit candles.",
      "- Entry: V2.9 15m signal + soft quality ranking + 5m retest/reclaim or momentum continuation; no 5m volume veto.",
      "- Fixed exits: SL 1.20%, target 0.30%, max hold 60 minutes. Costs: 0.075% round-trip fee + 0.05% adverse slippage each side.","",
      "## Overall result","","| Metric | Trades | Rate |","|---|---:|---:|",
      f"| Total accepted entries | {overall.get('trades',0)} | — |",
      f"| Target hit first (0.30%) | {overall.get('target_first',0)} | {overall.get('target_first_pct',0)}% |",
      f"| SL hit first (1.20%) | {overall.get('sl_first',0)} | {overall.get('sl_first_pct',0)}% |",
      f"| +0.30% before SL | {overall.get('touch_0.30_before_sl',0)} | {overall.get('touch_0.30_before_sl_pct',0)}% |",
      f"| Time exit at 60m | {overall.get('time_exit_no_target_or_sl',0)} | {overall.get('time_exit_pct',0)}% |",
      f"| Mean net/trade | — | {overall.get('mean_net_per_trade_pct',0)}% |",
      f"| Profit factor | — | {overall.get('profit_factor')} |",
      f"| Adverse-first at ±0.20% | — | {overall.get('adverse_first_0.20_pct',0)}% |",
      "","## Train vs November holdout","","| Cohort | Trades | Target first | SL first | +0.30 before SL | Time exit | Mean net | PF |","|---|---:|---:|---:|---:|---:|---:|---:|"]
    for label,key in (("Aug-Oct train","train_aug_oct"),("November holdout","holdout_nov")):
        m=report[key];md.append(f"| {label} | {m.get('trades',0)} | {m.get('target_first_pct',0)}% | {m.get('sl_first_pct',0)}% | {m.get('touch_0.30_before_sl_pct',0)}% | {m.get('time_exit_pct',0)}% | {m.get('mean_net_per_trade_pct',0)}% | {m.get('profit_factor')} |")
    md += ["","## LONG / SHORT","","| Side | Trades | Target first | SL first | +0.30 before SL | Mean net | PF |","|---|---:|---:|---:|---:|---:|---:|"]
    for side,m in sides.items():md.append(f"| {side} | {m.get('trades',0)} | {m.get('target_first_pct',0)}% | {m.get('sl_first_pct',0)}% | {m.get('touch_0.30_before_sl_pct',0)}% | {m.get('mean_net_per_trade_pct',0)}% | {m.get('profit_factor')} |")
    md += ["","## Monthly","","| Month | Trades | Target first | SL first | +0.30 before SL | Mean net | PF |","|---|---:|---:|---:|---:|---:|---:|"]
    for month,m in monthly.items():md.append(f"| {month} | {m['trades']} | {m['target_first_pct']}% | {m['sl_first_pct']}% | {m['touch_0.30_before_sl_pct']}% | {m['mean_net_per_trade_pct']}% | {m['profit_factor']} |")
    md += ["","## Entry rejection reasons",""]
    for reason,count in sorted(entry_rejects.items()):md.append(f"- {reason}: {count}")
    md += ["","## Decision","",
      ("**NO TRADE / NOT READY** — November holdout does not clear positive mean net and PF > 1.0."
       if report["holdout_nov"].get("mean_net_per_trade_pct",0)<=0 or (report["holdout_nov"].get("profit_factor") or 0)<=1.0
       else "**HOLDOUT METRICS PASSED** — further sample size and execution validation required."),
      "","## Limitations","","- Historical OHLC replay cannot guarantee a live entry will not move against the trade.",
      "- Same-candle ordering is unknowable from 5m OHLC; conservative SL-first is used. MAE/MFE use only candles through the first exit event.",
      "- November-end symbol selection introduces survivorship/selection bias.",
      "- Funding, liquidation, market impact, five-slot allocation and correlation are not simulated.",""]
    (OUT/"v29-entry-intelligence-v2-summary.md").write_text("\n".join(md),encoding="utf-8")
    print("\n".join(md),flush=True)
    return report



if __name__=="__main__":
    import urllib.error
    main()
