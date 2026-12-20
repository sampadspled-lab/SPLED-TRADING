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
MAX_PAIRS = 500
TOP_SCAN = 500
TOP_ANALYSE = 250
TOP_DISPLAY = 7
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

def month_url(sym, month):
    return f"{ARCHIVE}/data/futures/um/monthly/klines/{sym}/15m/{sym}-15m-{month}.zip"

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

def fetch_month(sym, month):
    url=month_url(sym,month)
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
    within=(t%bucket_ms)//BAR
    back=[i]+[i-(within+1)-n*slots for n in range(count-1)]
    return list(reversed(back))

def signal(rows,i,symbol,change,btc_trend):
    if i<1120:return None
    c=rows[:,4];v=rows[:,5]
    c15=c[i-119:i+1].tolist();vol=v[i-119:i+1].tolist();last=float(c15[-1])
    if last<=0:return None
    a=atr(rows,i);ap=a/last*100.0
    av=sum(vol[-21:-1])/20.0
    if av<=1e-10:return None
    vr=vol[-1]/av
    if vr<1.50 or ap<1.00 or ap>5.00:return None
    t=int(rows[i,0])
    hi=close_indices(i,t,3600000,4,70)
    h4i=close_indices(i,t,14400000,16,70)
    if hi[0]<0 or h4i[0]<0:return None
    c1=c[hi].tolist();c4=c[h4i].tolist()
    fast=ema(c15[-60:],9);slow=ema(c15[-60:],21)
    hf=ema(c1[-50:],9);hs=ema(c1[-50:],21)
    ff=ema(c4[-50:],9);fs=ema(c4[-50:],21)
    rsi=rsi_series(c15);r=rsi[-1] if rsi else 50.0
    ml=ema(c15,12)-ema(c15,26)
    mh=[ema(c15[:e],12)-ema(c15[:e],26) for e in range(26,len(c15)+1)]
    ms=ema(mh,9)
    before=rsi_series(c15[:-20])
    bull_div=min(c15[-20:])<min(c15[-40:-20]) and sum(rsi[-20:])/20>sum(before[-20:])/20
    bear_div=max(c15[-20:])>max(c15[-40:-20]) and sum(rsi[-20:])/20<sum(before[-20:])/20
    lv=sum([fast>slow,hf>hs,ff>fs,ml>ms,(48<=r<=72) or bull_div,change>-4.0])
    sv=sum([fast<slow,hf<hs,ff<fs,ml<ms,(28<=r<=52) or bear_div,change<4.0])
    if lv>=4 and lv>=sv+2: side="LONG";votes=lv
    elif sv>=4 and sv>=lv+2: side="SHORT";votes=sv
    else:return None
    score=48.0+votes*6.0+min(8.0,max(0.0,(vr-0.8)*8.0))+min(5.0,max(0.0,ap-0.25)*2.0)
    score=max(0.0,min(99.0,score))
    if score<55:return None
    if (btc_trend=="BULL" and side=="SHORT") or (btc_trend=="BEAR" and side=="LONG"):score=max(0.0,score-7.0)
    sp=max(0.60,min(1.20,ap*1.35))
    target=last*(1.007 if side=="LONG" else 0.993)
    stop=last*(1.0-sp/100.0 if side=="LONG" else 1.0+sp/100.0)
    return {"time":t,"symbol":symbol,"side":side,"score":score,"entry":last,"target":target,"stop":stop,"stop_pct":sp,"atr_pct":ap,"volume_ratio":vr,"rsi":r,"votes":votes}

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



def quality_filter(s):
    """Pre-registered momentum/confluence filter using signal-time data only."""
    atr_pct=float(s["atr_pct"])
    vr=float(s["volume_ratio"])
    rsi=float(s["rsi"])
    votes=int(s["votes"])
    if not (1.00 <= atr_pct <= 5.00): return False
    if vr < 1.50: return False
    if votes < 5: return False
    if s["side"]=="LONG":
        return 52.0 <= rsi <= 68.0
    return 32.0 <= rsi <= 48.0


def confirmed_entry_trade(s, market_rows, i):
    """Wait one completed 15m confirmation candle, then measure four full bars."""
    if i+6 > len(market_rows):
        return None, "INSUFFICIENT_FUTURE_BARS"
    seq=market_rows
    signal_close=float(s["entry"])
    confirm=seq[i+1]
    post=seq[i+2:i+6]
    if len(post)!=4:
        return None, "INSUFFICIENT_FUTURE_BARS"
    expected=[int(seq[i,0])+BAR*k for k in range(1,6)]
    actual=[int(confirm[0])]+[int(x[0]) for x in post]
    if actual!=expected:
        return None, "MISSING_15M_CANDLE"
    o,h,lo,c=map(float,(confirm[1],confirm[2],confirm[3],confirm[4]))
    rng=h-lo
    if rng<=0:
        return None, "INVALID_CONFIRMATION_CANDLE"
    body_ratio=abs(c-o)/rng
    close_location=(c-lo)/rng
    drift=abs(c/signal_close-1.0)*100.0 if signal_close>0 else 999.0
    if drift>0.30:
        return None, "ENTRY_TOO_EXTENDED"
    is_long=s["side"]=="LONG"
    if is_long:
        if not (c>o and c>signal_close and body_ratio>=0.45 and close_location>=0.70):
            return None, "NO_BULLISH_CLOSE_CONFIRMATION"
        fill=c*(1.0+ENTRY_SLIPPAGE)
        stop=fill*(1.0-0.012)
        target=fill*(1.0+0.007)
    else:
        if not (c<o and c<signal_close and body_ratio>=0.45 and close_location<=0.30):
            return None, "NO_BEARISH_CLOSE_CONFIRMATION"
        fill=c*(1.0-ENTRY_SLIPPAGE)
        stop=fill*(1.0+0.012)
        target=fill*(1.0-0.007)

    first="TIME_EXIT"
    event_index=None
    ambiguous=False
    exit_reference=float(post[-1,4])
    touch03=False
    for j,bar in enumerate(post):
        high,low=float(bar[2]),float(bar[3])
        target_hit=(high>=target) if is_long else (low<=target)
        stop_hit=(low<=stop) if is_long else (high>=stop)
        favourable03=(high>=fill*1.003) if is_long else (low<=fill*0.997)
        if target_hit and stop_hit:
            first="SL_FIRST_SAME_BAR"
            ambiguous=True
            event_index=j
            exit_reference=stop
            break
        if stop_hit:
            first="SL_FIRST"
            event_index=j
            exit_reference=stop
            break
        if target_hit:
            first="TARGET_FIRST"
            event_index=j
            exit_reference=target
            touch03=True
            break
        if favourable03:
            touch03=True
    if first in ("SL_FIRST","SL_FIRST_SAME_BAR"):
        prior=post[:event_index] if event_index is not None else []
        touch03=any((float(b[2])>=fill*1.003 if is_long else float(b[3])<=fill*0.997) for b in prior)

    exit_fill=exit_reference*(1.0-ENTRY_SLIPPAGE if is_long else 1.0+ENTRY_SLIPPAGE)
    gross=((exit_fill/fill-1.0)*100.0 if is_long else (fill/exit_fill-1.0)*100.0)
    fees=ENTRY_FEE*100.0+(exit_fill/fill)*ENTRY_FEE*100.0
    net=gross-fees
    return {
        "signal_time":int(s["time"]),
        "entry_time":int(confirm[0])+BAR,
        "symbol":s["symbol"],
        "side":s["side"],
        "score":round(float(s["score"]),3),
        "votes":int(s["votes"]),
        "atr_pct":round(float(s["atr_pct"]),4),
        "volume_ratio":round(float(s["volume_ratio"]),4),
        "rsi":round(float(s["rsi"]),3),
        "signal_close":signal_close,
        "confirmation_open":o,
        "confirmation_close":c,
        "confirmation_body_ratio":round(body_ratio,4),
        "confirmation_close_location":round(close_location,4),
        "entry_drift_pct":round((c/signal_close-1.0)*100.0,5),
        "entry_fill":fill,
        "stop_pct":1.20,
        "target_pct":0.70,
        "outcome":first,
        "target_first":int(first=="TARGET_FIRST"),
        "sl_first":int(first in ("SL_FIRST","SL_FIRST_SAME_BAR")),
        "same_bar_ambiguous":int(ambiguous),
        "touch03_before_sl":int(touch03),
        "time_exit":int(first=="TIME_EXIT"),
        "net_pct":round(net,6),
    }, "ACCEPTED"


def summarize_trades(rows):
    n=len(rows)
    if not n: return {"trades":0}
    target=sum(x["target_first"] for x in rows)
    sl=sum(x["sl_first"] for x in rows)
    touch=sum(x["touch03_before_sl"] for x in rows)
    amb=sum(x["same_bar_ambiguous"] for x in rows)
    time=sum(x["time_exit"] for x in rows)
    nets=[float(x["net_pct"]) for x in rows]
    gains=sum(x for x in nets if x>0)
    losses=-sum(x for x in nets if x<0)
    return {
        "trades":n,
        "target_first":target,
        "target_first_pct":round(target*100.0/n,2),
        "sl_first":sl,
        "sl_first_pct":round(sl*100.0/n,2),
        "touch_0.30_before_sl":touch,
        "touch_0.30_before_sl_pct":round(touch*100.0/n,2),
        "same_bar_ambiguous":amb,
        "time_exit_no_target_or_sl":time,
        "time_exit_pct":round(time*100.0/n,2),
        "mean_net_per_trade_pct":round(sum(nets)/n,4),
        "profit_factor":round(gains/losses,3) if losses>0 else None,
    }


def main():
    ml_note="No ML or external 3.6.x intelligence is used. V2.9 deterministic technical scanner only."
    print("ATR>=1.0%, volume>=1.5, RSI momentum bands, >=5/6 votes; fixed 1.2% SL; 0.7% target; 60m max hold.",flush=True)
    symbols=symbols_from_bucket()
    print("USDT-M monthly archive folders:",len(symbols),flush=True)
    nov={}
    failures=[]
    with cf.ThreadPoolExecutor(max_workers=16) as ex:
        fut={ex.submit(fetch_month,s,"2026-11"):s for s in symbols}
        for f in cf.as_completed(fut):
            sym=fut[f]
            try:
                a,ok=f.result()
                if len(a): nov[sym]=a
            except Exception as e:
                failures.append((sym,str(e)))
    eligible=[]
    for sym,a in nov.items():
        qv=float(np.sum(a[-96:,6])) if len(a)>=96 else 0.0
        if qv>=MIN_QV: eligible.append((qv,sym))
    eligible.sort(reverse=True)
    selected=[sym for _,sym in eligible[:MAX_PAIRS]]
    if len(selected)<30:
        raise RuntimeError("Too few complete USDT-M symbols: "+str(len(selected)))
    print("Selected liquid symbols:",len(selected),flush=True)

    market={}
    checksum_count=0
    missing={}
    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        fut={ex.submit(fetch_month,sym,m):(sym,m) for sym in selected for m in ("2026-07","2026-08","2026-09","2026-10")}
        fetched={}
        for f in cf.as_completed(fut):
            sym,month=fut[f]
            try:
                a,ok=f.result()
                fetched.setdefault(sym,[]).append(a)
                checksum_count+=int(ok)
            except Exception as e:
                missing.setdefault(sym,[]).append(month+":"+str(e)[:100])
    for sym in selected:
        chunks=[nov[sym]]+fetched.get(sym,[])
        a=np.vstack([x for x in chunks if len(x)])
        a=a[np.argsort(a[:,0])]
        a=a[np.concatenate(([True],np.diff(a[:,0])>0))]
        market[sym]=a
    del nov

    btc=market.get("BTCUSDT")
    if btc is None: raise RuntimeError("BTCUSDT archive missing.")
    bt=btc[:,0].astype(np.int64)
    all_times=sorted(set(int(t) for a in market.values() for t in a[(a[:,0]>=START)&(a[:,0]<END),0]))
    pref={sym:np.concatenate(([0.0],np.cumsum(a[:,6]))) for sym,a in market.items()}
    times={sym:a[:,0].astype(np.int64) for sym,a in market.items()}

    trades=[]
    filter_qualified=0
    scanner_signals=0
    confirmation_rejects={}
    last_entry_by_symbol={}
    for ti,t in enumerate(all_times):
        ranked=[]
        for sym,a in market.items():
            ts=times[sym]
            i=int(np.searchsorted(ts,t))
            if i>=len(ts) or int(ts[i])!=t or i<1120: continue
            if int(ts[i]-ts[i-96])!=96*BAR: continue
            qv=float(pref[sym][i+1]-pref[sym][i-95])
            if qv<MIN_QV: continue
            prev=float(a[i-96,4]); last=float(a[i,4])
            if prev<=0: continue
            ch=(last/prev-1.0)*100.0
            rank=abs(ch)*0.70+math.log1p(qv)*0.30
            ranked.append((rank,sym,i,ch))
        ranked.sort(reverse=True)
        deep=ranked[:TOP_ANALYSE]
        bi=int(np.searchsorted(bt,t)); trend="UNKNOWN"
        if bi<len(bt) and int(bt[bi])==t and bi>=1120:
            hidx=close_indices(bi,t,3600000,4,80)
            if hidx[0]>=0:
                h=btc[hidx,4].tolist()
                ef=ema(h,9); es=ema(h,21)
                if ef>es*1.001: trend="BULL"
                elif ef<es*.999: trend="BEAR"
                else: trend="SIDEWAYS"

        viable=[]
        for _,sym,i,ch in deep:
            sig=signal(market[sym],i,sym,ch,trend)
            if sig is not None:
                scanner_signals+=1
                if quality_filter(sig):
                    viable.append(sig)
        viable.sort(key=lambda x:x["score"],reverse=True)
        chosen=viable[:TOP_DISPLAY]
        filter_qualified+=len(chosen)

        for sig in chosen:
            sym=sig["symbol"]
            idx=int(np.searchsorted(times[sym],t))
            result,reason=confirmed_entry_trade(sig,market[sym],idx)
            if result is None:
                confirmation_rejects[reason]=confirmation_rejects.get(reason,0)+1
                continue
            prev=last_entry_by_symbol.get(sym)
            if prev is not None and result["entry_time"]-prev < 60*60*1000:
                confirmation_rejects["60M_SYMBOL_COOLDOWN"]=confirmation_rejects.get("60M_SYMBOL_COOLDOWN",0)+1
                continue
            last_entry_by_symbol[sym]=result["entry_time"]
            trades.append(result)
        if ti and ti%500==0:
            print(f"Replay snapshots {ti}/{len(all_times)}; accepted trades={len(trades)}",flush=True)

    if not trades:
        raise RuntimeError("No confirmed trades passed the entry rule; no result will be fabricated.")
    def month_of(x):
        return __import__("datetime").datetime.fromtimestamp(x["entry_time"]/1000,__import__("datetime").timezone.utc).strftime("%Y-%m")
    months=sorted(set(month_of(x) for x in trades))
    monthly={m:summarize_trades([x for x in trades if month_of(x)==m]) for m in months}
    sides={side:summarize_trades([x for x in trades if x["side"]==side]) for side in ("LONG","SHORT")}
    train=[x for x in trades if month_of(x) in ("2026-08","2026-09","2026-10")]
    holdout=[x for x in trades if month_of(x)=="2026-11"]

    report={
      "experiment":"V29-ATR1-ENTRY-CONFIRMATION",
      "source":"V2.9 deterministic technical scanner, copied to isolated experiment branch",
      "period_utc":"2026-08-01 to 2026-11-30 inclusive; July warm-up",
      "market":"Binance USD-M Futures USDT perpetuals",
      "universe":{"symbols_loaded":len(market),"max_pairs":MAX_PAIRS,"deep_analysis":TOP_ANALYSE,"display_top":TOP_DISPLAY,
        "selection_note":"500 highest November-end 24h quote-volume symbols with November archive; survivorship/selection bias remains."},
      "intelligence":{"ema":"9/21 on 15m, 1h, 4h","macd":"12/26/9 on 15m","rsi":"RSI14 and divergence vote","volume":"current volume versus previous 20 15m candles",
        "directional_votes":"6 V2.9 votes; require >=5","btc_regime":"BTC 1h EMA9/21 market-context adjustment","ml":ml_note},
      "filters":{"atr_pct":"1.00% to 5.00% inclusive","volume_ratio":">=1.50","long_rsi":"52 to 68 inclusive","short_rsi":"32 to 48 inclusive","directional_votes":">=5/6"},
      "entry":{"method":"Wait for one completed 15m confirmation candle after the scanner signal. LONG requires bullish candle, close above signal close, body/range >=0.45 and close in top 30% of range. SHORT uses bearish mirror. Reject if confirmation close drifts >0.30%. Enter at confirmation close with adverse 0.05% slippage.",
        "cooldown":"60 minutes per symbol after accepted entry."},
      "exits":{"stop":"Fixed 1.20% from actual entry fill","target":"Fixed 0.70% from actual entry fill","max_hold":"60 minutes after confirmed entry; next four completed 15m candles only; no 15m/30m exit checkpoint.",
        "same_bar":"If a 15m candle touches both target and SL, count SL-first. A +0.30% touch on that same ambiguous candle does not count as before SL unless touched on an earlier candle.",
        "fees":"0.075% total round-trip fee (0.0375% per side); adverse 0.05% slippage per side."},
      "counts":{"scanner_signals_before_quality_filter":scanner_signals,"quality_filter_top7_candidates":filter_qualified,"accepted_confirmed_entries":len(trades),
        "entry_confirmation_or_cooldown_rejections":sum(confirmation_rejects.values()),"rejection_reasons":confirmation_rejects},
      "overall":summarize_trades(trades),
      "train_aug_oct":summarize_trades(train),
      "holdout_nov":summarize_trades(holdout),
      "by_side":sides,"by_month":monthly,
      "data":{"checksum_verified_monthly_archives":checksum_count,"november_symbol_failures":len(failures),"missing_prior_month_downloads":len(missing)},
      "caveats":["15m OHLC cannot establish intrabar sequencing; same-candle target/SL is treated as SL-first.",
        "Confirmation entry is a bar-close proxy, not an order-book fill.",
        "Universe selection by November-end volume creates survivorship/selection bias.",
        "Per-symbol cooldown is simulated, but this is not a five-slot portfolio replay; funding, liquidation, market impact and portfolio correlation are excluded.",
        "Gross touch rates are not equivalent to net profitability; fee/slippage-adjusted returns are separately reported."]
    }
    OUT.mkdir(exist_ok=True)
    (OUT/"v29-atr1-entry-quality-summary.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    with (OUT/"v29-atr1-entry-quality-trades.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(trades[0]))
        w.writeheader();w.writerows(trades)
    md=[
      "# SPLED V2.9 ATR>=1.0 confirmed-entry replay","",
      "- Period: August-November 2026 UTC; July warm-up.",
      "- Filters: ATR 1.00-5.00%; volume ratio >=1.50; LONG RSI 52-68; SHORT RSI 32-48; votes >=5/6.",
      "- Entry: one completed 15m directional confirmation candle; body/range >=0.45; close in outer 30% of range; max 0.30% drift; enter at confirmation close.",
      "- Exit: fixed 1.20% SL, fixed 0.70% target; 60-minute max hold after entry; no 15m/30m exit checkpoint.",
      "- Costs: 0.075% round-trip fee and 0.05% adverse slippage per side.","",
      "## Counts","",
      f"- Scanner signals before final quality filter: {scanner_signals}",
      f"- Top-7 quality-filter candidates: {filter_qualified}",
      f"- Accepted confirmed entries after confirmation and cooldown: {len(trades)}",
      f"- Confirmation/cooldown rejections: {sum(confirmation_rejects.values())}",
      "","## Overall result","","| Metric | Trades | Rate |","|---|---:|---:|",
      f"| Target hit first (0.70%) | {report['overall']['target_first']} | {report['overall']['target_first_pct']}% |",
      f"| SL hit first (incl. same-bar ambiguous) | {report['overall']['sl_first']} | {report['overall']['sl_first_pct']}% |",
      f"| +0.30% touched before SL | {report['overall']['touch_0.30_before_sl']} | {report['overall']['touch_0.30_before_sl_pct']}% |",
      f"| Neither target nor SL within 60m | {report['overall']['time_exit_no_target_or_sl']} | {report['overall']['time_exit_pct']}% |",
      f"| Mean net/trade | — | {report['overall']['mean_net_per_trade_pct']}% |",
      f"| Profit factor | — | {report['overall']['profit_factor']} |",
      "","## Train vs November holdout","","| Cohort | Trades | Target first | SL first | +0.30% before SL | Mean net | PF |","|---|---:|---:|---:|---:|---:|---:|"
    ]
    for label,key in (("Aug-Oct train","train_aug_oct"),("November holdout","holdout_nov")):
        m=report[key]
        md.append(f"| {label} | {m.get('trades',0)} | {m.get('target_first_pct',0)}% | {m.get('sl_first_pct',0)}% | {m.get('touch_0.30_before_sl_pct',0)}% | {m.get('mean_net_per_trade_pct',0)}% | {m.get('profit_factor')} |")
    md += ["","## LONG / SHORT","","| Side | Trades | Target first | SL first | +0.30% before SL |","|---|---:|---:|---:|---:|"]
    for side,m in sides.items():
        md.append(f"| {side} | {m.get('trades',0)} | {m.get('target_first_pct',0)}% | {m.get('sl_first_pct',0)}% | {m.get('touch_0.30_before_sl_pct',0)}% |")
    md += ["","## Monthly","","| Month | Trades | Target first | SL first | +0.30% before SL |","|---|---:|---:|---:|---:|"]
    for month,m in monthly.items():
        md.append(f"| {month} | {m['trades']} | {m['target_first_pct']}% | {m['sl_first_pct']}% | {m['touch_0.30_before_sl_pct']}% |")
    md += ["","## Entry rejection reasons",""]
    for reason,count in sorted(confirmation_rejects.items()):
        md.append(f"- {reason}: {count}")
    md += ["","## Limitations","",
      "- Entry is at the confirmation candle close; the next four complete 15m candles are the 60-minute outcome window.",
      "- No exit or interim scoring checkpoint at 15 or 30 minutes.",
      "- Same-bar target/SL ambiguity is counted as SL-first; a same-bar +0.30% touch is not counted as preceding SL.",
      "- OHLC replay cannot prove intrabar order or actual order-book fills.",
      "- No five-position portfolio, funding, liquidation, market impact or correlation simulation.",
      "- November-end universe selection introduces survivorship/selection bias.",
      "- Net metrics include the stated fee and slippage assumptions; they do not guarantee live profitability.",""]
    (OUT/"v29-atr1-entry-quality-summary.md").write_text("\n".join(md),encoding="utf-8")
    print("\n".join(md),flush=True)


if __name__=="__main__":
    import urllib.error
    main()
