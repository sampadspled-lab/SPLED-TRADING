#!/usr/bin/env python3
import concurrent.futures as cf
import csv, hashlib, io, json, math, re, sys, urllib.parse, urllib.request, xml.etree.ElementTree as ET, zipfile
from pathlib import Path
import numpy as np

ARCHIVE = "https://data.binance.vision"
S3 = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
MONTHS = ["2026-08", "2026-09", "2026-10", "2026-11"]
START = 1788220800000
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

def confirmed_pivot_levels(candles, half=2):
    """Return confirmed swing highs/lows using only candles closed by decision time."""
    highs = []
    lows = []
    n = len(candles)
    for j in range(half, n - half):
        h = float(candles[j, 2])
        lo = float(candles[j, 3])
        left_right_highs = [float(x) for x in candles[j-half:j+half+1, 2]]
        left_right_lows = [float(x) for x in candles[j-half:j+half+1, 3]]
        if h >= max(left_right_highs):
            highs.append(h)
        if lo <= min(left_right_lows):
            lows.append(lo)
    return highs, lows

def build_dynamic_levels(rows, i, hi, h4i, last, atr_value, side,
                         fast, slow, hf, hs, ff, fs, macd, macd_signal,
                         rsi_value, volume_ratio):
    """Choose per-trade structural stop and target from data known at signal time."""
    direction = 1.0 if side == "LONG" else -1.0
    buffer = atr_value * 0.12

    recent15 = rows[max(0, i - 63):i + 1]
    recent1h = rows[hi[-40:]] if len(hi) else recent15[:0]
    recent4h = rows[h4i[-24:]] if len(h4i) else recent15[:0]

    p15h, p15l = confirmed_pivot_levels(recent15)
    p1hh, p1hl = confirmed_pivot_levels(recent1h)
    p4hh, p4hl = confirmed_pivot_levels(recent4h)

    high_levels = ([(x, "15m") for x in p15h] +
                   [(x, "1h") for x in p1hh] +
                   [(x, "4h") for x in p4hh])
    low_levels = ([(x, "15m") for x in p15l] +
                  [(x, "1h") for x in p1hl] +
                  [(x, "4h") for x in p4hl])

    if side == "LONG":
        supports = [(x, tf) for x, tf in low_levels if x < last - 0.10 * atr_value]
        if supports:
            support, stop_source = max(supports, key=lambda z: z[0])
        else:
            support = float(np.min(recent15[-12:, 3]))
            stop_source = "12-bar-low-fallback"
        stop = support - buffer

        # Aim just in front of the nearest confirmed resistance with enough room
        # to cover ordinary round-trip execution costs. No fixed TP percentage.
        min_room = max(last * 0.0035, atr_value * 0.35)
        resistances = [(x, tf) for x, tf in high_levels
                       if x >= last + min_room + buffer]
        if resistances:
            resistance, target_source = min(resistances, key=lambda z: z[0])
            target = resistance - buffer
        else:
            ema_push = max(0.0, min(2.0, ((fast-slow)+(hf-hs)+(ff-fs))/(3.0*atr_value)))
            macd_push = max(0.0, min(1.0, (macd-macd_signal)/atr_value))
            rsi_push = max(0.0, min(1.0, (rsi_value-50.0)/25.0))
            volume_push = max(0.0, min(1.0, (volume_ratio-2.0)/3.0))
            target_atr = 0.65 + 0.35*ema_push + 0.20*macd_push + 0.15*rsi_push + 0.10*volume_push
            target = last + atr_value * target_atr
            target_source = "indicator-momentum-ATR-projection"
    else:
        resistances = [(x, tf) for x, tf in high_levels if x > last + 0.10 * atr_value]
        if resistances:
            resistance, stop_source = min(resistances, key=lambda z: z[0])
        else:
            resistance = float(np.max(recent15[-12:, 2]))
            stop_source = "12-bar-high-fallback"
        stop = resistance + buffer

        min_room = max(last * 0.0035, atr_value * 0.35)
        supports = [(x, tf) for x, tf in low_levels
                    if x <= last - min_room - buffer]
        if supports:
            support, target_source = max(supports, key=lambda z: z[0])
            target = support + buffer
        else:
            ema_push = max(0.0, min(2.0, -((fast-slow)+(hf-hs)+(ff-fs))/(3.0*atr_value)))
            macd_push = max(0.0, min(1.0, -(macd-macd_signal)/atr_value))
            rsi_push = max(0.0, min(1.0, (50.0-rsi_value)/25.0))
            volume_push = max(0.0, min(1.0, (volume_ratio-2.0)/3.0))
            target_atr = 0.65 + 0.35*ema_push + 0.20*macd_push + 0.15*rsi_push + 0.10*volume_push
            target = last - atr_value * target_atr
            target_source = "indicator-momentum-ATR-projection"

    if side == "LONG" and not (stop < last < target):
        return None
    if side == "SHORT" and not (target < last < stop):
        return None

    stop_pct = abs(last / stop - 1.0) * 100.0 if side == "SHORT" else abs(stop / last - 1.0) * 100.0
    target_pct = abs(target / last - 1.0) * 100.0
    if not all(math.isfinite(x) and x > 0 for x in (stop, target, stop_pct, target_pct)):
        return None
    return {
        "target": target, "stop": stop, "stop_pct": stop_pct,
        "target_pct": target_pct, "target_source": target_source,
        "stop_source": stop_source,
    }

def signal(rows,i,symbol,change,btc_trend):
    if i<1120:return None
    c=rows[:,4];v=rows[:,5]
    c15=c[i-119:i+1].tolist();vol=v[i-119:i+1].tolist();last=float(c15[-1])
    if last<=0:return None
    a=atr(rows,i);ap=a/last*100.0
    av=sum(vol[-21:-1])/20.0
    if av<=1e-10:return None
    vr=vol[-1]/av
    if vr<1.50 or not(0.80<=ap<=4.5):return None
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
    levels = build_dynamic_levels(rows, i, hi, h4i, last, a, side,
                                  fast, slow, hf, hs, ff, fs, ml, ms, r, vr)
    if levels is None:
        return None
    return {"time":t,"symbol":symbol,"side":side,"score":score,"entry":last,
            "target":levels["target"],"stop":levels["stop"],"stop_pct":levels["stop_pct"],
            "target_pct":levels["target_pct"],"target_source":levels["target_source"],
            "stop_source":levels["stop_source"],"atr_pct":ap,"volume_ratio":vr,"rsi":r,"votes":votes}

ENTRY_GUARD_DRIFT_PCT = 0.20
ENTRY_SLIPPAGE = 0.0005
ENTRY_FEE = 0.001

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
        "entry_dynamic_target_price": None,
        "entry_dynamic_stop_price": None,
        "entry_target_distance_pct": None,
        "entry_stop_distance_pct": None,
        "entry_target_source": s.get("target_source"),
        "entry_stop_source": s.get("stop_source"),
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
    out.update({
        "entry_dynamic_target_price": target,
        "entry_dynamic_stop_price": stop,
        "entry_target_distance_pct": target_move * 100.0,
        "entry_stop_distance_pct": stop_move * 100.0,
    })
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
    """Only the two user-fixed eligibility floors; no extra RSI/vote/upper-volume gates."""
    return (float(s["atr_pct"]) >= 0.80 and
            float(s["volume_ratio"]) >= 2.00)

def simulate_decision_trade(item):
    s = item["signal"]
    bars = item["bars"]
    fill = float(s["entry_fill_price"])
    target_price = float(s["entry_dynamic_target_price"])
    stop_price = float(s["entry_dynamic_stop_price"])
    if (not all(math.isfinite(x) and x > 0 for x in (fill, target_price, stop_price))
            or len(bars) < 4):
        return None
    long = s["side"] == "LONG"
    if (long and not stop_price < fill < target_price) or (not long and not target_price < fill < stop_price):
        return None

    stop_pct = abs(stop_price / fill - 1.0) * 100.0
    target_pct = abs(target_price / fill - 1.0) * 100.0
    reward_risk = target_pct / stop_pct if stop_pct > 0 else None

    outcome = "TIME_EXIT"
    exit_reference = float(bars[-1, 4])
    for bar in bars:
        high, low = float(bar[2]), float(bar[3])
        target_hit = high >= target_price if long else low <= target_price
        stop_hit = low <= stop_price if long else high >= stop_price
        if target_hit and stop_hit:
            outcome = "SAME_BAR_STOP"; exit_reference = stop_price; break
        if stop_hit:
            outcome = "STOP"; exit_reference = stop_price; break
        if target_hit:
            outcome = "TARGET"; exit_reference = target_price; break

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
        "time": int(s["time"]), "symbol": s["symbol"], "side": s["side"],
        "score": float(s["score"]), "votes": int(s["votes"]),
        "atr_pct": float(s["atr_pct"]), "volume_ratio": float(s["volume_ratio"]),
        "rsi": float(s["rsi"]), "entry_fill": fill,
        "dynamic_target_price": target_price, "dynamic_stop_price": stop_price,
        "target_pct": target_pct, "stop_pct": stop_pct, "reward_risk": reward_risk,
        "target_source": s.get("entry_target_source"),
        "stop_source": s.get("entry_stop_source"),
        "outcome": outcome, "target_hit": int(outcome == "TARGET"),
        "stop_hit": int(outcome in ("STOP", "SAME_BAR_STOP")),
        "stop_only": int(outcome == "STOP"), "ambiguous": int(outcome == "SAME_BAR_STOP"),
        "time_exit": int(outcome == "TIME_EXIT"),
        "touch03_15m": int(touched(bars[:1], 0.30)),
        "touch03_30m": int(touched(bars[:2], 0.30)),
        "touch03_60m": int(touched(bars, 0.30)), "net_pct": net_pct,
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
    targets = [float(t["target_pct"]) for t in trades]
    stops = [float(t["stop_pct"]) for t in trades]
    rr = [float(t["reward_risk"]) for t in trades if t["reward_risk"] is not None]
    source_counts = {}
    for t in trades:
        src = str(t.get("target_source") or "unknown")
        source_counts[src] = source_counts.get(src, 0) + 1
    return {
        "trades": n, "stop_first_pct": pct("stop_hit"),
        "stop_only_pct": pct("stop_only"), "same_bar_ambiguous_pct": pct("ambiguous"),
        "target_hit_pct": pct("target_hit"), "time_exit_pct": pct("time_exit"),
        "touch_0.30_15m_pct": pct("touch03_15m"),
        "touch_0.30_30m_pct": pct("touch03_30m"),
        "touch_0.30_60m_pct": pct("touch03_60m"),
        "net_positive_pct": round(100.0 * sum(x > 0 for x in nets) / n, 2),
        "mean_net_per_trade_pct": round(sum(nets) / n, 4),
        "median_net_per_trade_pct": round(float(np.median(nets)), 4),
        "profit_factor": round(wins / losses, 3) if losses > 0 else None,
        "average_target_distance_pct": round(sum(targets) / n, 4),
        "average_stop_distance_pct": round(sum(stops) / n, 4),
        "average_reward_risk": round(sum(rr) / len(rr), 3) if rr else None,
        "target_source_counts": source_counts,
    }

def run_blind_decision_engine(signals, market, times):
    # Signal decisions are fixed from already-closed candles and existing V2.9
    # indicators. Next-open is only the executable fill proxy; later bars score it.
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
    if len(train_filtered) < 500 or len(holdout_filtered) < 100:
        raise RuntimeError(
            f"Insufficient dynamic-decision data: train={len(train_filtered)}, holdout={len(holdout_filtered)}"
        )

    train_filtered_trades = [r for x in train_filtered if (r := simulate_decision_trade(x)) is not None]
    holdout_filtered_trades = [r for x in holdout_filtered if (r := simulate_decision_trade(x)) is not None]
    train_baseline_trades = [r for x in train_baseline if (r := simulate_decision_trade(x)) is not None]
    holdout_baseline_trades = [r for x in holdout_baseline if (r := simulate_decision_trade(x)) is not None]

    report = {
        "period_utc": "2026-09-01 to 2026-11-30",
        "training_period_utc": "2026-09-01 to 2026-10-31",
        "untouched_holdout_utc": "2026-11-01 to 2026-11-30",
        "decision_type": "Deterministic decisions from existing V2.9 technical indicators and confirmed price structure; no ML and no future/outcome columns in level selection.",
        "entry_rule": {
            "scanner": "Existing V2.9 scanner: 15m/1h/4h EMA direction, RSI/divergence, MACD, volume and BTC regime vote.",
            "fixed_eligibility": "ATR% minimum 0.80 and volume ratio minimum 2.00x; no additional RSI bands, vote>=5 gate, 1.50% ATR cap, or 3.00x volume cap.",
            "entry_price": "Existing scanner decision on a completed 15m candle; next 15m open plus adverse 0.05% slippage is the executable fill proxy.",
            "execution_guard": "Reject if next-open drift exceeds 0.20% or if the precomputed dynamic target/stop boundary has already been crossed.",
            "cooldown": "60-minute per-symbol cooldown after accepted entry."
        },
        "exit_rule": {
            "stop": "Per-trade nearest confirmed support/resistance pivot from trailing 15m/1h/4h candles, with a 0.12 ATR buffer; fallback to trailing 12-bar extreme.",
            "target": "Per-trade nearest confirmed opposing pivot beyond an execution-cost room; if none, project target distance from aligned EMA, MACD, RSI and volume momentum scaled by ATR.",
            "max_holding_time": "60 minutes; close at the fourth 15m candle close if neither dynamic level is reached.",
            "same_bar": "If one 15m candle touches both dynamic target and dynamic stop, count as stop-first conservatively.",
            "costs": "0.05% adverse entry slippage + 0.05% adverse exit slippage; 0.10% fee per side. Funding and market impact excluded."
        },
        "selection": {
            "method": "No fixed TP/SL percentage or train-selected ATR multiplier/R:R. Every signal computes its own structural target and stop from decision-time indicators and confirmed pivots.",
            "train_metrics": summarize_decision_trades(train_filtered_trades),
            "holdout_metrics": summarize_decision_trades(holdout_filtered_trades),
            "no_trade_gate": "Not approved for deployment unless untouched holdout mean net return per trade is positive and profit factor exceeds 1.0."
        },
        "baseline_with_same_dynamic_levels": {
            "training": summarize_decision_trades(train_baseline_trades),
            "holdout": summarize_decision_trades(holdout_baseline_trades)
        },
        "filtered_decision_engine": {
            "training_entries_after_filter_and_cooldown": len(train_filtered),
            "holdout_entries_after_filter_and_cooldown": len(holdout_filtered),
            "training": summarize_decision_trades(train_filtered_trades),
            "holdout": summarize_decision_trades(holdout_filtered_trades)
        },
        "leakage_controls": [
            "Signal and structure levels use only candles closed at the signal timestamp.",
            "Pivots require their confirming candles to have already closed by the decision timestamp.",
            "Next-open fill is observed only for execution; no future high/low/close is used to set target or stop.",
            "Future candles are accessed only by the outcome scorer after entry, never by the level-selection function.",
            "November is untouched holdout and is not used to choose thresholds or parameters."
        ],
        "limitations": [
            "15m OHLC cannot establish intrabar order; same-bar target/stop is conservatively counted as stop.",
            "Universe is selected by November-end volume and includes only symbols with November archives; survivorship/look-ahead bias remains.",
            "Top-seven scanner snapshots can repeat the same symbol; cooldown reduces but does not eliminate all portfolio-level overlap.",
            "This is not a full five-slot portfolio simulation; collateral, cross-position correlation, funding, liquidation and impact are excluded.",
            "A 60-minute OHLC replay is a research test, not a verified live order-book fill."
        ]
    }

    OUT.joinpath("v2.9.0-usdm-blind-decision-summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    chosen_rows = []
    for cohort, items in (
        ("TRAIN_FILTERED", train_filtered),
        ("HOLDOUT_FILTERED", holdout_filtered),
        ("TRAIN_BASELINE", train_baseline),
        ("HOLDOUT_BASELINE", holdout_baseline),
    ):
        for item in items:
            trade = simulate_decision_trade(item)
            if trade:
                chosen_rows.append({"cohort": cohort, **trade})
    csv_path = OUT / "v2.9.0-usdm-blind-decision-trades.csv"
    if chosen_rows:
        with csv_path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(chosen_rows[0]))
            w.writeheader()
            w.writerows(chosen_rows)

    cohorts = [
        ("Baseline Sep-Oct", report["baseline_with_same_dynamic_levels"]["training"]),
        ("Baseline November", report["baseline_with_same_dynamic_levels"]["holdout"]),
        ("Filtered Sep-Oct", report["filtered_decision_engine"]["training"]),
        ("Filtered November holdout", report["filtered_decision_engine"]["holdout"]),
    ]
    md = [
        "# SPLED V2.9.0 dynamic technical-level blind replay", "",
        "- Market: Binance USD-M Futures USDT perpetuals.",
        "- Test window: 2026-09-01 through 2026-11-30 UTC.",
        "- Training period: September-October; untouched holdout: November.",
        "- No ML/model training. Existing V2.9 technical indicators are retained.",
        "- Entry, target and stop are decided without access to future candles.",
        "", "## Fixed eligibility floors", "",
        "| Rule | Value |", "|---|---:|",
        "| ATR | Minimum 0.80% |", "| Volume ratio | Minimum 2.00x |",
        "| Additional RSI/vote/upper-volume filters | None |",
        "", "## How levels are selected", "",
        "- Entry: existing scanner signal, executed at the next 15m open with a 0.20% drift guard.",
        "- Stop: nearest confirmed swing support/resistance plus a 0.12 ATR buffer.",
        "- Target: nearest confirmed opposing pivot; otherwise momentum projection using EMA, MACD, RSI, volume and ATR.",
        "- Maximum holding window: 60 minutes.",
        "", "## Results", "",
        "| Cohort | Trades | SL-first | Target hit | +0.3% 15m | +0.3% 30m | +0.3% 60m | Mean net/trade | PF |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|"
    ]
    for name, m in cohorts:
        md.append(
            f"| {name} | {m.get('trades',0)} | {m.get('stop_first_pct',0)}% | "
            f"{m.get('target_hit_pct',0)}% | {m.get('touch_0.30_15m_pct',0)}% | "
            f"{m.get('touch_0.30_30m_pct',0)}% | {m.get('touch_0.30_60m_pct',0)}% | "
            f"{m.get('mean_net_per_trade_pct',0)}% | {m.get('profit_factor',0)} |"
        )
    holdout = report["filtered_decision_engine"]["holdout"]
    md += [
        "", "## Dynamic level distances — November holdout", "",
        f"- Average target distance: {holdout.get('average_target_distance_pct')}%.",
        f"- Average stop distance: {holdout.get('average_stop_distance_pct')}%.",
        f"- Average reward/risk: {holdout.get('average_reward_risk')}.",
        f"- Target sources: {holdout.get('target_source_counts')}.",
        "", "## Decision", "",
        (
            "**NO TRADE / NOT READY**: untouched holdout mean net return is not positive or profit factor is not above 1.0."
            if holdout.get("mean_net_per_trade_pct", -999.0) <= 0 or (holdout.get("profit_factor") or 0.0) <= 1.0
            else "**HISTORICAL HOLDOUT GATE PASSED**: still requires separate portfolio and live-execution validation."
        ),
        "", "## Measurement notes", "",
        "- SL-first includes same-bar ambiguous target/SL candles and counts them as stop-first.",
        "- +0.3% touch is measured from actual simulated entry; it is not necessarily a profitable exit.",
        "- Fees and slippage are applied; funding, market impact, liquidation and portfolio concurrency are excluded.",
        "- The CSV records each selected trade's exact entry, dynamic target, dynamic stop, source levels and outcome.",
        "", "## Limitations", ""
    ]
    md += [f"- {x}" for x in report["limitations"]]
    OUT.joinpath("v2.9.0-usdm-blind-decision-summary.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md), flush=True)
    return report, chosen_rows


def main():
    import subprocess
    Path(".work/source").mkdir(parents=True, exist_ok=True)
    subprocess.run(["unzip","-q","SPLED_TRADING_V2_9_0_UNITTEST_FIXED_SOURCE.zip","-d",".work/source"],check=True)
    subprocess.run([sys.executable,".github/scripts/upgrade_live_signals.py"],check=True)
    subprocess.run([sys.executable,".github/scripts/port_usdm.py"],check=True)
    code=SRC.read_text(encoding="utf-8")
    model_asset=Path(".work/source/app/src/main/assets/ml_model.json")
    load_calls=[x.strip() for x in code.splitlines() if "MlModel.load(" in x]
    if model_asset.exists():
        raise RuntimeError("Packaged ML model asset exists; this run must load it instead of assuming technical-only scoring.")
    ml_note="The Kotlin source calls MlModel.load(assets.open(ml_model.json)), but the original APK source archive has no app/src/main/assets/ml_model.json (only .gitkeep). The load fails at runtime, MlModel.predict() returns null, and the APK uses technical-only scoring with mlAdjustment=0."
    print("ML audit:",ml_note,flush=True)
    symbols=symbols_from_bucket()
    print("USDT-M monthly archive folders:",len(symbols),flush=True)
    nov={}
    failures=[]
    with cf.ThreadPoolExecutor(max_workers=16) as ex:
        fut={ex.submit(fetch_month,s,"2026-11"):s for s in symbols}
        for f in cf.as_completed(fut):
            s=fut[f]
            try:
                a,ok=f.result()
                if len(a):nov[s]=a
            except Exception as e:failures.append((s,str(e)))
    eligible=[]
    for s,a in nov.items():
        qv=float(np.sum(a[-96:,6])) if len(a)>=96 else 0.0
        if qv>=MIN_QV:eligible.append((qv,s))
    eligible.sort(reverse=True)
    selected=[s for _,s in eligible[:MAX_PAIRS]]
    if len(selected)<30:raise RuntimeError("Too few complete USDT-M symbols for a meaningful replay: "+str(len(selected)))
    print("Selected symbols by final-24h USDT quote volume:",len(selected),flush=True)
    market={};checksum_count=0;missing={}
    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        fut={ex.submit(fetch_month,s,m):(s,m) for s in selected for m in ("2026-08","2026-09","2026-10")}
        fetched={}
        for f in cf.as_completed(fut):
            s,m=fut[f]
            try:
                a,ok=f.result()
                fetched.setdefault(s,[]).append(a)
                checksum_count+=int(ok)
            except Exception as e:missing.setdefault(s,[]).append(m+":"+str(e)[:100])
    for s in selected:
        chunks=[nov[s]]+fetched.get(s,[])
        a=np.vstack([x for x in chunks if len(x)])
        a=a[np.argsort(a[:,0])]
        a=a[np.concatenate(([True],np.diff(a[:,0])>0))]
        market[s]=a
    del nov
    btc=market.get("BTCUSDT")
    if btc is None:raise RuntimeError("BTCUSDT archive missing.")
    bt=btc[:,0].astype(np.int64)
    all_times=sorted(set(int(t) for a in market.values() for t in a[(a[:,0]>=START)&(a[:,0]<END),0]))
    pref={s:np.concatenate(([0.0],np.cumsum(a[:,6]))) for s,a in market.items()}
    times={s:a[:,0].astype(np.int64) for s,a in market.items()}
    signals=[]
    for ti,t in enumerate(all_times):
        ranked=[]
        for s,a in market.items():
            ts=times[s];i=int(np.searchsorted(ts,t))
            if i>=len(ts) or int(ts[i])!=t or i<1120:continue
            if int(ts[i]-ts[i-96])!=96*BAR:continue
            qv=float(pref[s][i+1]-pref[s][i-95])
            if qv<MIN_QV:continue
            prev=float(a[i-96,4]);last=float(a[i,4])
            if prev<=0:continue
            ch=(last/prev-1.0)*100.0
            rank=abs(ch)*.70+math.log1p(qv)*.30
            ranked.append((rank,s,i,ch))
        ranked.sort(reverse=True)
        deep=ranked[:TOP_ANALYSE]
        bi=int(np.searchsorted(bt,t));trend="UNKNOWN"
        if bi<len(bt) and int(bt[bi])==t and bi>=1120:
            hidx=close_indices(bi,t,3600000,4,80)
            if hidx[0]>=0:
                h=btc[hidx,4].tolist()
                ef=ema(h,9);es=ema(h,21)
                if ef>es*1.001:trend="BULL"
                elif ef<es*.999:trend="BEAR"
                else:trend="SIDEWAYS"
        viable=[]
        for _,s,i,ch in deep:
            sig=signal(market[s],i,s,ch,trend)
            if sig is not None:viable.append(sig)
        viable.sort(key=lambda x:x["score"],reverse=True)
        for sig in viable[:TOP_DISPLAY]:
            i=int(np.searchsorted(times[sig["symbol"]],t))
            ev=outcome(sig,market[sig["symbol"]],i)
            if ev is not None:signals.append(ev)
        if ti and ti%500==0:print(f"Replay snapshots {ti}/{len(all_times)}; signals={len(signals)}",flush=True)
    if not signals:raise RuntimeError("No evaluable signals from exact replay; refusing to invent statistics.")
    run_blind_decision_engine(signals, market, times)
    guard_accepted=[s for s in signals if s["entry_guard_accepted"]==1]
    cooldown_accepted=apply_cooldown(signals)
    reject_drift=sum(s["entry_reject_reason"]=="DRIFT_OVER_0.20" for s in signals)
    reject_crossed=sum(s["entry_reject_reason"]=="TARGET_OR_INVALIDATION_ALREADY_CROSSED" for s in signals)
    score60=[s for s in signals if s["score"]>=60.0]
    report={
      "source_base":"bf9448a758094e09f00c55f53673e6d0c2fef206",
      "usdm_apk_build_run":50424921973,
      "market":"Binance USD-M Futures USDT contracts",
      "period_utc":"2026-09-01 to 2026-11-30 inclusive",
      "interval":"15m signal snapshots; SL-free favourable touch checked over next 15m and 30m; legacy 60m comparison also retained",
      "universe":{"symbols":len(market),"scan_limit":TOP_SCAN,"deep_analysis_limit":TOP_ANALYSE,"display_top":TOP_DISPLAY,"selection":"500 highest final-24h quote-volume USDT-M symbols with November monthly archive"},
      "ml_status":ml_note,
      "data":{"checksum_verified_archive_count":checksum_count,"november_symbol_list_failures":len(failures),"symbols_with_missing_prior_months":len(missing)},
      "all_displayed_signals":stats(signals,"All displayed top-7 signals"),
      "paper_score60":stats(score60,"Signals score >= 60 (paper-engine entry threshold)"),
      "next_open_entry_guard": {
        "fill_proxy": "next completed 15m candle open with adverse 0.05% entry slippage",
        "guard": "absolute drift <= 0.20% from signal close and next open remains inside original signal target/stop boundaries",
        "signals": len(signals), "accepted": len(guard_accepted),
        "rejected_drift_over_0.20": reject_drift,
        "rejected_target_or_invalidation_crossed": reject_crossed,
        "accepted_pct": round(100.0*len(guard_accepted)/len(signals), 2),
        "guard_only": entry_stats(guard_accepted,"Next-open executable entry guard"),
        "guard_plus_60m_per_symbol_cooldown": entry_stats(cooldown_accepted,"Next-open guard + 60m per-symbol cooldown"),
        "target_sensitivity": {
          "guard_only": target_sensitivity_stats(guard_accepted),
          "guard_plus_60m_cooldown": target_sensitivity_stats(cooldown_accepted),
          "november_guard_only": target_sensitivity_stats([r for r in guard_accepted if __import__("datetime").datetime.fromtimestamp(int(r["time"])/1000, __import__("datetime").timezone.utc).strftime("%Y-%m") == "2026-11"]),
          "november_guard_plus_60m_cooldown": target_sensitivity_stats([r for r in cooldown_accepted if __import__("datetime").datetime.fromtimestamp(int(r["time"])/1000, __import__("datetime").timezone.utc).strftime("%Y-%m") == "2026-11"])
        }
      },
      "method":{"requested_analysis":"SL-free favourable price touch; stop-loss is ignored completely for 15m and 30m touch-rate metrics","horizons":"Next 1 completed 15m candle (15m) and next 2 completed 15m candles (maximum 30m), measured from signal close/entry","thresholds":"Gross favourable movement of 0.20% and 0.30%; LONG uses candle High, SHORT uses candle Low","same_candle":"These metrics count whether favourable threshold was touched at any time inside the horizon; no SL/target ordering is relevant","legacy_comparison":"Original 60m stop-aware metrics are retained only as a reference and are not the requested SL-free result","duplicate_signals":"Repeated per-15m scanner outputs are included; no per-symbol cooldown","costs":"Gross touches exclude fees, slippage and funding; app's estimated round-trip cost is roughly 0.30% before funding/impact"},
      "limits":"15m OHLC cannot prove intrabar order; selected universe is biased toward symbols with November archive and highest November-end 24h volume; scanner 24h tickers are approximated from rolling 15m candles."
    }
    (OUT/"v2.9.0-usdm-nextopen-entry-summary.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    cols=list(signals[0])
    with (OUT/"v2.9.0-usdm-nextopen-entry-outcomes.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=cols);w.writeheader();w.writerows(signals)
    md=["# SPLED V2.9.0 USDM accuracy replay","",f"- Source base: {report['source_base']}",f"- Period: {report['period_utc']} UTC",f"- Universe: {len(market)} USDT-M symbols; top 250 deep analysis; top 7 displayed",f"- ML: {ml_note}",""]
    for cohort in (report["all_displayed_signals"],report["paper_score60"]):
        md += [f"## {cohort['cohort']}","", "| Metric | Count | Rate |","|---|---:|---:|"]
        n=cohort.get("signals",0)
        for name,countkey,pctkey in [
          ("Signals","signals",None),("Target touched in 60m","target_touch_60m","target_touch_pct"),
          ("SL touched in 60m","sl_touch_60m","sl_touch_pct"),("Target first","target_first","target_first_pct"),
          ("SL first (conservative)","sl_first_conservative","sl_first_pct"),("0.3% gross touch any","0.3_touch_any","0.3_touch_any_pct"),
          ("0.3% gross before SL","0.3_before_sl","0.3_before_sl_pct"),("0.2% gross touch any","0.2_touch_any","0.2_touch_any_pct"),
          ("0.2% gross before SL (legacy 60m comparison)","0.2_before_sl","0.2_before_sl_pct"),
          ("0.2% touch in 15m, no SL","0.2_touch_15m_no_sl","0.2_touch_15m_no_sl_pct"),
          ("0.3% touch in 15m, no SL","0.3_touch_15m_no_sl","0.3_touch_15m_no_sl_pct"),
          ("0.2% touch in 30m, no SL","0.2_touch_30m_no_sl","0.2_touch_30m_no_sl_pct"),
          ("0.3% touch in 30m, no SL","0.3_touch_30m_no_sl","0.3_touch_30m_no_sl_pct"),
          ("Same-bar ambiguous","same_15m_bar_ambiguous",None)]:
            c=cohort.get(countkey,0);p=cohort.get(pctkey) if pctkey else None
            md.append(f"| {name} | {c} | {str(p)+'%' if p is not None else '—'} |")
        md.append("")
    md += ["## SL-free 15m/30m result definition","",
      "- The requested 15m metric checks only the next completed 15-minute candle after signal generation.",
      "- The requested 30m metric checks the next two completed 15-minute candles.",
      "- Stop-loss is ignored entirely for these four touch-rate metrics; no stop-before-touch filtering is applied.",
      "- LONG favourable movement uses candle High; SHORT favourable movement uses candle Low.",
      "", "## Important interpretation","",
      "- 0.20% and 0.30% are gross favourable-price touches, not necessarily net profitable exits.",
      "- The app's estimated round-trip fee/slippage is about 0.30% before funding/impact; 0.20% gross is normally still net-negative and 0.30% is roughly break-even.",
      "- The APK displays an ATR stop line but its PaperEngine does not enforce it; do not treat SL touch stats as actual automatic stop-outs.",
      "- Same 15m bar touching both target and stop is counted conservatively as SL first.",
      "- Repeated scanner signals are included. CSV contains each signal outcome.",
      "", "## Data/method limitations", "", report["limits"], "", json.dumps(report["data"],indent=2), ""]
    md += ["## Next-open entry execution guard", "",
      f"- Entry guard accepted {len(guard_accepted)} / {len(signals)} signals ({100.0*len(guard_accepted)/len(signals):.2f}%).",
      f"- Rejected for >0.20% drift: {reject_drift}.",
      f"- Rejected because target/invalidation was already crossed: {reject_crossed}.",
      "- Fill proxy: next 15m candle open plus adverse 0.05% entry slippage.",
      "- Guard+cooldown starts a 60m per-symbol cooldown only after an accepted entry.",
      "", "### Guard-only metrics", ""]
    for k,v in report["next_open_entry_guard"]["guard_only"].items():
        if k not in ("cohort","accepted_entries"): md.append(f"- {k}: {v}")
    md += ["", "### Guard + cooldown metrics", ""]
    for k,v in report["next_open_entry_guard"]["guard_plus_60m_per_symbol_cooldown"].items():
        if k not in ("cohort","accepted_entries"): md.append(f"- {k}: {v}")
    md += ["", "## Target sensitivity: 0.30%-0.70% versus the same ATR planning stop", "",
      "Each row is a per-entry simulation from the next-open fill. Exit on first target/stop; same 15m candle touching both is counted as a stop; if neither occurs within 60m, close at the fourth candle close. Exit slippage 0.05% and fee 0.10% per side are applied. Funding, liquidation and portfolio concurrency are excluded.", "",
      "### All accepted next-open entries (guard only)", "",
      "| Target | Target first | Stop first | Same-bar ambiguous | 60m time exit | Net-positive trades | Mean net/entry | Profit factor |",
      "|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for target, d in report["next_open_entry_guard"]["target_sensitivity"]["guard_only"].items():
        md.append(f"| {target} | {d['target_first_pct']}% | {d['stop_first_pct']}% | {d['same_bar_ambiguous_as_stop_pct']}% | {d['time_exit_pct']}% | {d['net_positive_pct']}% | {d['net_mean_per_entry_pct']}% | {d['profit_factor']} |")
    md += ["", "### Guard plus 60m per-symbol cooldown", "",
      "| Target | Target first | Stop first | Same-bar ambiguous | 60m time exit | Net-positive trades | Mean net/entry | Profit factor |",
      "|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for target, d in report["next_open_entry_guard"]["target_sensitivity"]["guard_plus_60m_cooldown"].items():
        md.append(f"| {target} | {d['target_first_pct']}% | {d['stop_first_pct']}% | {d['same_bar_ambiguous_as_stop_pct']}% | {d['time_exit_pct']}% | {d['net_positive_pct']}% | {d['net_mean_per_entry_pct']}% | {d['profit_factor']} |")
    md += ["", "### November-only cross-check (guard-only)", "",
      "| Target | Target first | Stop first | Same-bar ambiguous | 60m time exit | Net-positive trades | Mean net/entry | Profit factor |",
      "|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for target, d in report["next_open_entry_guard"]["target_sensitivity"]["november_guard_only"].items():
        md.append(f"| {target} | {d['target_first_pct']}% | {d['stop_first_pct']}% | {d['same_bar_ambiguous_as_stop_pct']}% | {d['time_exit_pct']}% | {d['net_positive_pct']}% | {d['net_mean_per_entry_pct']}% | {d['profit_factor']} |")
    md += ["", "### Limitations",
      "- Next 15m open is a bar-based proxy, not a verified order-book fill or the app's exact asynchronous ticker quote.",
      "- OHLC cannot prove intrabar order; same-bar target/ATR-stop events are marked ambiguous.",
      "- ATR stop-first is a research comparison only; the app's no-forced-stop behavior remains unchanged.",
      "- The cooldown replay is per-symbol, not a full five-slot portfolio simulation with capital, funding or liquidation.", ""]
    (OUT/"v2.9.0-usdm-nextopen-entry-summary.md").write_text("\n".join(md),encoding="utf-8")
    print("\n".join(md),flush=True)

if __name__=="__main__":
    import urllib.error
    main()
