#!/usr/bin/env python3
# Research-only replay: V2.9.0 source/ APK remain unchanged.
import itertools
import concurrent.futures as cf
import csv, hashlib, io, json, math, re, sys, urllib.parse, urllib.request, xml.etree.ElementTree as ET, zipfile
from pathlib import Path
import numpy as np

ARCHIVE = "https://data.binance.vision"
S3 = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
MONTHS = [f"2026-{m:02d}" for m in range(1, 12)]
START = 1767225600000  # 2026-01-01 00:00:00 UTC
END = 1796083200000    # 2026-12-01 00:00:00 UTC
DISCOVERY_START_MS = 1767225600000  # 2026-01-01
DISCOVERY_END_MS = 1772323200000    # 2026-03-01
VALIDATION_START_MS = 1772323200000 # 2026-03-01
VALIDATION_END_MS = 1777593600000   # 2026-05-01
TEST_WINDOWS = [
    ("TEST_1_MAY_2026", 1777593600000, 1780272000000),
    ("TEST_2_JULY_2026", 1782864000000, 1785542400000),
    ("TEST_3_SEPTEMBER_2026", 1788220800000, 1790812800000),
    ("TEST_4_NOVEMBER_2026", 1793491200000, 1796083200000),
]
SCAN_WINDOWS = [
    (DISCOVERY_START_MS, VALIDATION_END_MS),
    *[(start, end) for _, start, end in TEST_WINDOWS],
]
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

    stop_pct = abs(stop / last - 1.0) * 100.0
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
    # Reject any gap in the 280-hour indicator warm-up history.
    history = rows[i-1120:i+1, 0]
    if len(history) != 1121 or not np.all(np.diff(history) == BAR):
        return None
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
    macd_line=ema(c15,12)-ema(c15,26)
    macd_history=[ema(c15[:e],12)-ema(c15[:e],26) for e in range(26,len(c15)+1)]
    macd_signal_line=ema(macd_history,9)
    before=rsi_series(c15[:-20])
    bull_div=min(c15[-20:])<min(c15[-40:-20]) and sum(rsi[-20:])/20>sum(before[-20:])/20
    bear_div=max(c15[-20:])>max(c15[-40:-20]) and sum(rsi[-20:])/20<sum(before[-20:])/20
    lv=sum([fast>slow,hf>hs,ff>fs,macd_line>macd_signal_line,(48<=r<=72) or bull_div,change>-4.0])
    sv=sum([fast<slow,hf<hs,ff<fs,macd_line<macd_signal_line,(28<=r<=52) or bear_div,change<4.0])
    if lv>=4 and lv>=sv+2: side="LONG";votes=lv
    elif sv>=4 and sv>=lv+2: side="SHORT";votes=sv
    else:return None
    score=48.0+votes*6.0+min(8.0,max(0.0,(vr-0.8)*8.0))+min(5.0,max(0.0,ap-0.25)*2.0)
    score=max(0.0,min(99.0,score))
    if score<55:return None
    if (btc_trend=="BULL" and side=="SHORT") or (btc_trend=="BEAR" and side=="LONG"):score=max(0.0,score-7.0)
    levels = build_dynamic_levels(rows, i, hi, h4i, last, a, side,
                                  fast, slow, hf, hs, ff, fs, macd_line, macd_signal_line, r, vr)
    if levels is None:
        return None
    bar_open = float(rows[i, 1])
    bar_high = float(rows[i, 2])
    bar_low = float(rows[i, 3])
    bar_range = max(bar_high - bar_low, 1e-12)
    close_location = (last - bar_low) / bar_range
    body_ratio = abs(last - bar_open) / bar_range
    prior_high = float(np.max(rows[i-8:i, 2]))
    prior_low = float(np.min(rows[i-8:i, 3]))
    return {
        "time": t, "symbol": symbol, "side": side, "score": score, "entry": last,
        "target": levels["target"], "stop": levels["stop"], "stop_pct": levels["stop_pct"],
        "target_pct": levels["target_pct"], "target_source": levels["target_source"],
        "stop_source": levels["stop_source"], "atr_pct": ap, "volume_ratio": vr,
        "rsi": r, "votes": votes, "btc_trend": btc_trend,
        "ema15_aligned": bool(fast > slow) if side == "LONG" else bool(fast < slow),
        "ema1h_aligned": bool(hf > hs) if side == "LONG" else bool(hf < hs),
        "ema4h_aligned": bool(ff > fs) if side == "LONG" else bool(ff < fs),
        "close_location": close_location, "body_ratio": body_ratio,
        "breakout_long": bool(last > prior_high), "breakout_short": bool(last < prior_low),
        "change_24h_pct": float(change),
    }

ENTRY_GUARD_DRIFT_PCT = 0.20
ENTRY_SLIPPAGE = 0.0005
# User-confirmed primary assumption: 0.075% trading fee per side.
# A separate 0.10% per-side sensitivity is reported.
ENTRY_FEE = 0.00075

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

def bars_are_contiguous(bars, expected_count=4):
    if len(bars) != expected_count:
        return False
    timestamps = np.asarray(bars[:, 0], dtype=np.int64)
    return bool(np.all(np.diff(timestamps) == BAR))


def outcome(s,rows,i):
    fut=rows[i+1:i+5]
    if not bars_are_contiguous(fut, 4) or int(fut[0, 0]) != int(rows[i, 0]) + BAR:
        return None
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

def simulate_decision_trade(item, fee_rate=ENTRY_FEE):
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
    event_bar = 0
    for bar_no, bar in enumerate(bars, 1):
        high, low = float(bar[2]), float(bar[3])
        target_hit = high >= target_price if long else low <= target_price
        stop_hit = low <= stop_price if long else high >= stop_price
        if target_hit and stop_hit:
            outcome = "SAME_BAR_STOP"
            exit_reference = stop_price
            event_bar = bar_no
            break
        if stop_hit:
            outcome = "STOP"
            exit_reference = stop_price
            event_bar = bar_no
            break
        if target_hit:
            outcome = "TARGET"
            exit_reference = target_price
            event_bar = bar_no
            break

    exit_fill = exit_reference * (1.0 - ENTRY_SLIPPAGE if long else 1.0 + ENTRY_SLIPPAGE)
    gross_pct = ((exit_fill / fill - 1.0) * 100.0 if long
                 else (fill / exit_fill - 1.0) * 100.0)
    fees_pct = fee_rate * 100.0 + (exit_fill / fill) * fee_rate * 100.0
    net_pct = gross_pct - fees_pct

    def touched(window, move_pct):
        if not len(window):
            return False
        if long:
            return any(float(b[2]) >= fill * (1.0 + move_pct / 100.0) for b in window)
        return any(float(b[3]) <= fill * (1.0 - move_pct / 100.0) for b in window)

    # Strictly earlier candles only; same-candle ordering cannot be inferred from OHLC.
    prior_to_exit = bars[:event_bar - 1] if event_bar else bars
    # MFE/MAE include the exit candle but exclude all candles after the exit.
    active_bars = bars[:event_bar] if event_bar else bars
    if long:
        mfe = max(0.0, (max(float(b[2]) for b in active_bars) / fill - 1.0) * 100.0)
        mae = max(0.0, (1.0 - min(float(b[3]) for b in active_bars) / fill) * 100.0)
    else:
        mfe = max(0.0, (1.0 - min(float(b[3]) for b in active_bars) / fill) * 100.0)
        mae = max(0.0, (max(float(b[2]) for b in active_bars) / fill - 1.0) * 100.0)
    return {
        "time": int(s["time"]), "symbol": s["symbol"], "side": s["side"],
        "score": float(s["score"]), "votes": int(s["votes"]),
        "atr_pct": float(s["atr_pct"]), "volume_ratio": float(s["volume_ratio"]),
        "rsi": float(s["rsi"]), "btc_trend": s.get("btc_trend", "UNKNOWN"),
        "entry_fill": fill, "dynamic_target_price": target_price,
        "dynamic_stop_price": stop_price, "target_pct": target_pct,
        "stop_pct": stop_pct, "reward_risk": reward_risk,
        "target_source": s.get("entry_target_source"),
        "stop_source": s.get("entry_stop_source"),
        "outcome": outcome, "target_hit": int(outcome == "TARGET"),
        "stop_hit": int(outcome in ("STOP", "SAME_BAR_STOP")),
        "stop_only": int(outcome == "STOP"), "ambiguous": int(outcome == "SAME_BAR_STOP"),
        "time_exit": int(outcome == "TIME_EXIT"),
        "touch03_15m": int(touched(bars[:1], 0.30)),
        "touch03_30m": int(touched(bars[:2], 0.30)),
        "touch03_60m": int(touched(bars, 0.30)),
        "touch03_before_exit": int(touched(prior_to_exit, 0.30)),
        "MFE_60m_pct": round(mfe, 5), "MAE_60m_pct": round(mae, 5),
        "net_pct": net_pct,
    }


def summarize_decision_trades(trades):
    n = len(trades)
    if not n:
        return {"trades": 0}

    def pct(key):
        return round(100.0 * sum(int(t[key]) for t in trades) / n, 2)

    nets = [float(t["net_pct"]) for t in trades]
    gains = sum(x for x in nets if x > 0)
    losses = -sum(x for x in nets if x < 0)
    targets = [float(t["target_pct"]) for t in trades]
    stops = [float(t["stop_pct"]) for t in trades]
    rr = [float(t["reward_risk"]) for t in trades if t["reward_risk"] is not None]
    source_counts = {}
    for t in trades:
        src = str(t.get("target_source") or "unknown")
        source_counts[src] = source_counts.get(src, 0) + 1

    cumulative = peak = max_drawdown = 0.0
    for trade in sorted(trades, key=lambda x: int(x["time"])):
        cumulative += float(trade["net_pct"])
        peak = max(peak, cumulative)
        max_drawdown = max(max_drawdown, peak - cumulative)

    resolved = sum(int(t["target_hit"] or t["stop_hit"]) for t in trades)
    return {
        "trades": n,
        "target_hit_pct": pct("target_hit"),
        "stop_first_pct": pct("stop_hit"),
        "stop_only_pct": pct("stop_only"),
        "same_bar_ambiguous_pct": pct("ambiguous"),
        "time_exit_pct": pct("time_exit"),
        "resolved_target_vs_stop_accuracy_pct": round(
            100.0 * sum(int(t["target_hit"]) for t in trades) / resolved, 2
        ) if resolved else None,
        "touch_0.30_15m_pct": pct("touch03_15m"),
        "touch_0.30_30m_pct": pct("touch03_30m"),
        "touch_0.30_60m_pct": pct("touch03_60m"),
        "touch_0.30_before_exit_pct": pct("touch03_before_exit"),
        "net_positive_pct": round(100.0 * sum(x > 0 for x in nets) / n, 2),
        "mean_net_per_trade_pct": round(sum(nets) / n, 4),
        "median_net_per_trade_pct": round(float(np.median(nets)), 4),
        "profit_factor": round(gains / losses, 3) if losses > 0 else None,
        "max_drawdown_trade_sequence_pct": round(max_drawdown, 4),
        "average_target_distance_pct": round(sum(targets) / n, 4),
        "average_stop_distance_pct": round(sum(stops) / n, 4),
        "average_reward_risk": round(sum(rr) / len(rr), 3) if rr else None,
        "target_source_counts": source_counts,
    }


def cooldown_items(items):
    chosen = []
    last_by_symbol = {}
    for item in sorted(items, key=lambda x: int(x["signal"]["time"])):
        s = item["signal"]
        symbol = s["symbol"]
        timestamp = int(s["time"])
        previous = last_by_symbol.get(symbol)
        if previous is None or timestamp - previous >= DECISION_COOLDOWN_MS:
            chosen.append(item)
            last_by_symbol[symbol] = timestamp
    return chosen


def segment_features(s):
    atr_value = float(s["atr_pct"])
    volume_value = float(s["volume_ratio"])
    rsi_value = float(s["rsi"])
    votes_value = int(s["votes"])
    score_value = float(s["score"])

    atr_bin = ("0.8-1.2" if atr_value < 1.2 else
               "1.2-2.0" if atr_value < 2.0 else
               "2.0-3.0" if atr_value < 3.0 else "3.0-4.5")
    volume_bin = ("1.5-2.0" if volume_value < 2.0 else
                  "2.0-3.0" if volume_value < 3.0 else
                  "3.0-5.0" if volume_value < 5.0 else "5.0+")
    rsi_bin = ("<30" if rsi_value < 30 else
               "30-40" if rsi_value < 40 else
               "40-50" if rsi_value < 50 else
               "50-60" if rsi_value < 60 else
               "60-70" if rsi_value < 70 else "70+")
    votes_bin = "4" if votes_value == 4 else "5" if votes_value == 5 else "6+"
    score_bin = "<80" if score_value < 80 else "80-90" if score_value < 90 else "90+"
    return {
        "atr": atr_bin, "volume": volume_bin, "rsi": rsi_bin,
        "side": str(s["side"]), "votes": votes_bin, "score": score_bin,
        "btc_regime": str(s.get("btc_trend", "UNKNOWN")),
    }


def add_segment_groups(items, groups):
    dimensions = ("atr", "volume", "rsi", "side", "votes", "score", "btc_regime")
    for item in items:
        features = segment_features(item["signal"])
        for size in (1, 2, 3):
            for dims in itertools.combinations(dimensions, size):
                key = (dims, tuple(features[name] for name in dims))
                groups.setdefault(key, []).append(item)


def segment_matches(item, rule):
    features = segment_features(item["signal"])
    return all(features[name] == value
               for name, value in zip(rule["dimensions"], rule["values"]))


def trades_for_items(items):
    kept = cooldown_items(items)
    return [trade for item in kept
            if (trade := simulate_decision_trade(item)) is not None]


def run_blind_decision_engine(signals, market, times):
    all_items = []
    for s in signals:
        if int(s.get("entry_guard_accepted", 0)) != 1:
            continue
        symbol = s["symbol"]
        timestamp = int(s["time"])
        i = int(np.searchsorted(times[symbol], timestamp))
        future_bars = market[symbol][i + 1:i + 5]
        if not bars_are_contiguous(future_bars, 4) or int(future_bars[0, 0]) != timestamp + BAR:
            continue
        all_items.append({"signal": s, "bars": future_bars})

    if not all_items:
        raise RuntimeError("No accepted next-open entries with a complete 60-minute outcome window.")

    discovery_items = [x for x in all_items
                       if DISCOVERY_START_MS <= int(x["signal"]["time"]) < DISCOVERY_END_MS]
    validation_items = [x for x in all_items
                        if VALIDATION_START_MS <= int(x["signal"]["time"]) < VALIDATION_END_MS]
    if len(discovery_items) < 250 or len(validation_items) < 150:
        raise RuntimeError(
            f"Insufficient chronological discovery/validation data: "
            f"discovery={len(discovery_items)}, validation={len(validation_items)}"
        )

    discovery_groups = {}
    validation_groups = {}
    add_segment_groups(discovery_items, discovery_groups)
    add_segment_groups(validation_items, validation_groups)

    candidates = []
    for (dims, values), group_items in discovery_groups.items():
        discovery_trades = trades_for_items(group_items)
        discovery_metrics = summarize_decision_trades(discovery_trades)
        if discovery_metrics.get("trades", 0) < 80:
            continue
        validation_group = validation_groups.get((dims, values), [])
        validation_trades = trades_for_items(validation_group)
        validation_metrics = summarize_decision_trades(validation_trades)
        train_mean = float(discovery_metrics.get("mean_net_per_trade_pct", -999.0))
        train_pf = float(discovery_metrics.get("profit_factor") or 0.0)
        sample = int(discovery_metrics["trades"])
        adjusted_score = train_mean * math.sqrt(sample / (sample + 150.0)) - 0.0005 * (len(dims) - 1)
        candidates.append({
            "dimensions": list(dims), "values": list(values),
            "training_discovery": discovery_metrics,
            "validation_preview": validation_metrics,
            "selection_score": round(adjusted_score, 6),
            "training_profit_factor": train_pf,
        })

    if not candidates:
        raise RuntimeError("No micro-segment met the minimum 80-trade discovery sample.")

    # Validation preview is deliberately excluded from the sorting/selection formula.
    candidates.sort(
        key=lambda c: (
            c["selection_score"],
            c["training_profit_factor"],
            c["training_discovery"]["trades"],
        ),
        reverse=True
    )
    selected_rule = {"dimensions": candidates[0]["dimensions"], "values": candidates[0]["values"]}

    selected_discovery_items = [x for x in discovery_items if segment_matches(x, selected_rule)]
    selected_validation_items = [x for x in validation_items if segment_matches(x, selected_rule)]
    selected_discovery_trades = trades_for_items(selected_discovery_items)
    selected_validation_trades = trades_for_items(selected_validation_items)

    report = {
        "strategy": "V2.9.0 technical scanner + decision-time structure levels + frozen micro-segment gate",
        "market": "Binance USD-M Futures USDT perpetuals",
        "entry": {
            "scanner": "Existing 15m/1h/4h EMA, RSI/divergence, MACD, ATR, volume and BTC-regime voting",
            "fill": "Next 15m open plus adverse 0.05% slippage; reject drift above 0.20% or already-crossed levels",
            "cooldown": "60-minute per-symbol cooldown",
        },
        "dynamic_exit": {
            "stop": "Nearest confirmed support/resistance from 15m/1h/4h structure plus 0.12 ATR buffer; 12-bar extreme fallback",
            "target": "Nearest confirmed opposing pivot with execution room; otherwise EMA/MACD/RSI/volume momentum projection scaled by ATR",
            "max_holding": "60 minutes; time exit at fourth 15m candle close",
            "same_bar": "Conservative stop-first when target and stop touch in the same candle",
            "costs": "0.05% adverse slippage and 0.10% fee per side; funding/impact excluded",
        },
        "segment_discovery": {
            "discovery": "2026-01-01 to 2026-02-28 UTC",
            "validation": "2026-03-01 to 2026-04-30 UTC",
            "features": ["ATR", "volume ratio", "RSI", "side", "votes", "score", "BTC regime"],
            "search": "All observed single-, pair- and three-feature bucket combinations",
            "minimum_discovery_sample_after_cooldown": 80,
            "selection_uses_validation": False,
            "selected_rule": selected_rule,
            "selected_discovery_metrics": summarize_decision_trades(selected_discovery_trades),
            "selected_validation_metrics": summarize_decision_trades(selected_validation_trades),
            "top_25_training_segments": candidates[:25],
        },
        "four_separate_time_tests": {},
        "leakage_controls": [
            "Signal and structure use only already-closed candles.",
            "Confirmed swing pivots require their right-side confirmation candles to have closed before decision time.",
            "Rule selection uses Jan-Feb only; March-April is validation and not used in ranking.",
            "The frozen rule is tested on four non-overlapping periods: May, July, September and November 2026.",
            "No holdout period is tuned after its result is observed.",
            "Same-candle target/stop ambiguity is conservatively scored as stop-first.",
        ],
        "limitations": [
            "The symbol universe is selected using November-end quote volume; historical survivorship/look-ahead bias remains.",
            "15m OHLC cannot establish intrabar order; same-bar target/stop is conservatively stop-first.",
            "+0.30% measures gross favourable excursion and is not a net-win measure; modeled round-trip costs are about 0.30% before funding/impact.",
            "Drawdown is sequential trade PnL, not five-slot portfolio drawdown; concurrency, collateral, funding, liquidation and correlation are excluded.",
            "Next 15m open is a bar-based proxy, not a verified order-book fill.",
        ],
    }

    rows_for_csv = []
    for label, selected_items in (
        ("DISCOVERY_SELECTED", selected_discovery_items),
        ("VALIDATION_SELECTED", selected_validation_items),
    ):
        for item in cooldown_items(selected_items):
            trade = simulate_decision_trade(item)
            if trade is not None:
                rows_for_csv.append({"cohort": label, **trade})

    for test_name, start_ms, end_ms in TEST_WINDOWS:
        period_items = [x for x in all_items
                        if start_ms <= int(x["signal"]["time"]) < end_ms]
        baseline_items = cooldown_items(period_items)
        candidate_items = [x for x in period_items if segment_matches(x, selected_rule)]
        selected_items = cooldown_items(candidate_items)
        baseline_trades = [t for x in baseline_items
                           if (t := simulate_decision_trade(x)) is not None]
        candidate_trades = [t for x in selected_items
                            if (t := simulate_decision_trade(x)) is not None]
        report["four_separate_time_tests"][test_name] = {
            "raw_accepted_entries": len(period_items),
            "baseline_after_cooldown": summarize_decision_trades(baseline_trades),
            "selected_segment_after_cooldown": summarize_decision_trades(candidate_trades),
        }
        rows_for_csv.extend({"cohort": f"{test_name}_BASELINE", **t} for t in baseline_trades)
        rows_for_csv.extend({"cohort": f"{test_name}_SELECTED_SEGMENT", **t} for t in candidate_trades)

    combined_baseline = [r for r in rows_for_csv if r["cohort"].endswith("_BASELINE")]
    combined_candidate = [r for r in rows_for_csv if r["cohort"].endswith("_SELECTED_SEGMENT")]
    report["combined_four_test_baseline"] = summarize_decision_trades(combined_baseline)
    report["combined_four_test_selected_segment"] = summarize_decision_trades(combined_candidate)

    (OUT / "v2.9.0-usdm-microsegment-4period-summary.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    if rows_for_csv:
        with (OUT / "v2.9.0-usdm-microsegment-4period-trades.csv").open(
            "w", newline="", encoding="utf-8"
        ) as f:
            writer = csv.DictWriter(f, fieldnames=list(rows_for_csv[0]))
            writer.writeheader()
            writer.writerows(rows_for_csv)

    md = [
        "# SPLED V2.9.0 USD-M — Micro-segment and four-period validation", "",
        "- Existing V2.9.0 scanner retained; production APK/strategy source is not changed.",
        "- Entry: next 15m open proxy with 0.20% drift guard.",
        "- Target/SL: dynamic multi-timeframe structure and momentum, not fixed percentages.",
        "- Maximum holding: 60 minutes. Fees/slippage modeled; funding and impact excluded.", "",
        "## Frozen segment rule", "",
        f"- Selected rule: {json.dumps(selected_rule, sort_keys=True)}",
        f"- Jan-Feb discovery: {json.dumps(report['segment_discovery']['selected_discovery_metrics'], sort_keys=True)}",
        f"- Mar-Apr validation: {json.dumps(report['segment_discovery']['selected_validation_metrics'], sort_keys=True)}", "",
        "## Four non-overlapping time tests", "",
        "| Window | Cohort | Trades | Target first | SL first | Ambiguous | +0.3% 15m | +0.3% 30m | +0.3% 60m | +0.3% before exit | Net positive | Mean net | PF | Trade-sequence DD |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for test_name, period in report["four_separate_time_tests"].items():
        for cohort_name, key in (
            ("All-signal baseline", "baseline_after_cooldown"),
            ("Frozen micro-segment", "selected_segment_after_cooldown"),
        ):
            m = period[key]
            md.append(
                f"| {test_name} | {cohort_name} | {m.get('trades',0)} | "
                f"{m.get('target_hit_pct','—')}% | {m.get('stop_first_pct','—')}% | "
                f"{m.get('same_bar_ambiguous_pct','—')}% | {m.get('touch_0.30_15m_pct','—')}% | "
                f"{m.get('touch_0.30_30m_pct','—')}% | {m.get('touch_0.30_60m_pct','—')}% | "
                f"{m.get('touch_0.30_before_exit_pct','—')}% | {m.get('net_positive_pct','—')}% | "
                f"{m.get('mean_net_per_trade_pct','—')}% | {m.get('profit_factor','—')} | "
                f"{m.get('max_drawdown_trade_sequence_pct','—')}% |"
            )

    md += [
        "", "## Top training segments (Jan-Feb only)", "",
        "| Rank | Features | Segment | Trades | Target first | SL first | +0.3% 30m | Mean net | PF |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for rank, candidate in enumerate(candidates[:25], 1):
        m = candidate["training_discovery"]
        md.append(
            f"| {rank} | {','.join(candidate['dimensions'])} | {','.join(candidate['values'])} | "
            f"{m.get('trades',0)} | {m.get('target_hit_pct','—')}% | "
            f"{m.get('stop_first_pct','—')}% | {m.get('touch_0.30_30m_pct','—')}% | "
            f"{m.get('mean_net_per_trade_pct','—')}% | {m.get('profit_factor','—')} |"
        )
    md += [
        "", "## How to read +0.3%", "",
        "- +0.3% 15m/30m/60m is a gross favourable excursion measured from the executable entry fill.",
        "- Those touch rates are independent of the dynamic exit event; they are not net win rates.",
        "- +0.3% before exit requires a strictly earlier candle; a touch in the exit candle is excluded.",
        "- Net PnL applies modeled fees and slippage; it excludes funding, market impact and liquidation.", "",
        "## Decision gate", "",
        "**NOT VALIDATED** unless March-April validation and all four independent test windows have positive net expectancy and PF above 1.0.",
        "", "## Limitations", "",
    ]
    md.extend(f"- {x}" for x in report["limitations"])
    (OUT / "v2.9.0-usdm-microsegment-4period-summary.md").write_text(
        "\n".join(md), encoding="utf-8"
    )
    print("\n".join(md), flush=True)
    return report, rows_for_csv




# ---------------------------------------------------------------------------
# V2.9 short-term research fixes: technical-only rules, no model/ML dependency.
# Discovery Jan-Feb -> frozen validation Mar-Apr -> untouched test windows.
# ---------------------------------------------------------------------------
SHORTTERM_GATES = ("MOMENTUM_CONFIRM", "BREAKOUT_CONFIRM")
SHORTTERM_TARGETS = (0.30, 0.40, 0.50, 0.60, 0.70, 0.80)
SHORTTERM_MIN_STOP_PCT = 0.25
SHORTTERM_MAX_STOP_PCT = 0.90


def shortterm_gate(s, gate_name):
    side = s["side"]
    atr_value = float(s["atr_pct"])
    volume_ratio = float(s["volume_ratio"])
    rsi_value = float(s["rsi"])
    change_24h = float(s["change_24h_pct"])
    close_location = float(s["close_location"])
    body_ratio = float(s["body_ratio"])

    if not (0.80 <= atr_value <= 2.00):
        return False
    if not (1.50 <= volume_ratio <= 5.00):
        return False
    if int(s["votes"]) < 5:
        return False
    if not (s["ema15_aligned"] and s["ema1h_aligned"] and s["ema4h_aligned"]):
        return False
    if body_ratio < 0.35:
        return False

    btc = str(s.get("btc_trend", "UNKNOWN"))
    if (side == "LONG" and btc == "BEAR") or (side == "SHORT" and btc == "BULL"):
        return False

    if side == "LONG":
        if not (50.0 <= rsi_value <= 68.0 and close_location >= 0.62):
            return False
        if not (-1.0 <= change_24h <= 8.0):
            return False
        if gate_name == "BREAKOUT_CONFIRM" and not bool(s["breakout_long"]):
            return False
    elif side == "SHORT":
        if not (32.0 <= rsi_value <= 50.0 and close_location <= 0.38):
            return False
        if not (-8.0 <= change_24h <= 1.0):
            return False
        if gate_name == "BREAKOUT_CONFIRM" and not bool(s["breakout_short"]):
            return False
    else:
        return False

    if gate_name not in SHORTTERM_GATES:
        raise ValueError(f"Unknown gate: {gate_name}")
    return True


def shortterm_structural_stop(rows, i, side):
    entry_reference = float(rows[i, 4])
    atr_value = atr(rows, i)
    if not math.isfinite(entry_reference) or entry_reference <= 0 or atr_value <= 0:
        return None

    structure = rows[max(0, i - 11):i + 1]
    if len(structure) < 8:
        return None

    buffer = atr_value * 0.10
    if side == "LONG":
        stop_price = float(np.min(structure[:, 3])) - buffer
        stop_pct = (entry_reference - stop_price) / entry_reference * 100.0
    else:
        stop_price = float(np.max(structure[:, 2])) + buffer
        stop_pct = (stop_price - entry_reference) / entry_reference * 100.0

    if not (SHORTTERM_MIN_STOP_PCT <= stop_pct <= SHORTTERM_MAX_STOP_PCT):
        return None
    return stop_price, stop_pct


def simulate_shortterm_trade(s, rows, i, target_pct, fee_rate=ENTRY_FEE):
    future = rows[i + 1:i + 5]
    if not bars_are_contiguous(future, 4) or int(future[0, 0]) != int(rows[i, 0]) + BAR:
        return None

    side = str(s["side"])
    long = side == "LONG"
    signal_entry = float(rows[i, 4])
    market_open = float(future[0, 1])
    if signal_entry <= 0 or market_open <= 0 or not math.isfinite(market_open):
        return None

    drift_pct = (market_open / signal_entry - 1.0) * 100.0
    if abs(drift_pct) > ENTRY_GUARD_DRIFT_PCT + 1e-9:
        return None

    stop_data = shortterm_structural_stop(rows, i, side)
    if stop_data is None:
        return None
    _, stop_pct = stop_data

    fill = market_open * (1.0 + ENTRY_SLIPPAGE if long else 1.0 - ENTRY_SLIPPAGE)
    target_price = fill * (1.0 + target_pct / 100.0 if long else 1.0 - target_pct / 100.0)
    stop_price = fill * (1.0 - stop_pct / 100.0 if long else 1.0 + stop_pct / 100.0)

    outcome = "TIME_EXIT"
    exit_reference = float(future[-1, 4])
    event_bar = 0
    for bar_number, bar in enumerate(future, 1):
        high, low = float(bar[2]), float(bar[3])
        target_hit = high >= target_price if long else low <= target_price
        stop_hit = low <= stop_price if long else high >= stop_price
        if target_hit and stop_hit:
            outcome = "SAME_BAR_STOP"
            exit_reference = stop_price
            event_bar = bar_number
            break
        if stop_hit:
            outcome = "STOP"
            exit_reference = stop_price
            event_bar = bar_number
            break
        if target_hit:
            outcome = "TARGET"
            exit_reference = target_price
            event_bar = bar_number
            break

    exit_fill = exit_reference * (1.0 - ENTRY_SLIPPAGE if long else 1.0 + ENTRY_SLIPPAGE)
    gross_pct = ((exit_fill / fill - 1.0) * 100.0 if long
                 else (fill / exit_fill - 1.0) * 100.0)
    fees_pct = fee_rate * 100.0 + (exit_fill / fill) * fee_rate * 100.0
    net_pct = gross_pct - fees_pct

    prior = future[:event_bar - 1] if event_bar else future
    # MFE/MAE must stop at the first exit event; post-exit candles are not part of the trade.
    active_bars = future[:event_bar] if event_bar else future
    if long:
        mfe = max(0.0, (max(float(b[2]) for b in active_bars) / fill - 1.0) * 100.0)
        mae = max(0.0, (1.0 - min(float(b[3]) for b in active_bars) / fill) * 100.0)
        touch03 = any(float(b[2]) >= fill * 1.003 for b in prior)
    else:
        mfe = max(0.0, (1.0 - min(float(b[3]) for b in active_bars) / fill) * 100.0)
        mae = max(0.0, (max(float(b[2]) for b in active_bars) / fill - 1.0) * 100.0)
        touch03 = any(float(b[3]) <= fill * 0.997 for b in prior)

    return {
        "time": int(s["time"]), "symbol": s["symbol"], "side": side,
        "gate": None, "target_pct": float(target_pct), "stop_pct": float(stop_pct),
        "entry_drift_pct": round(drift_pct, 6), "entry_fill": fill,
        "target_price": target_price, "stop_price": stop_price,
        "outcome": outcome, "target_hit": int(outcome == "TARGET"),
        "stop_hit": int(outcome in ("STOP", "SAME_BAR_STOP")),
        "ambiguous": int(outcome == "SAME_BAR_STOP"), "time_exit": int(outcome == "TIME_EXIT"),
        "touch03_before_exit": int(touch03), "MFE_60m_pct": round(mfe, 5),
        "MAE_60m_pct": round(mae, 5), "gross_pct": round(gross_pct, 6),
        "fees_pct": round(fees_pct, 6), "net_pct": round(net_pct, 6),
        "fee_rate_per_side": fee_rate,
    }


def shortterm_summary(trades):
    n = len(trades)
    if n == 0:
        return {"trades": 0}
    nets = [float(t["net_pct"]) for t in trades]
    gains = sum(x for x in nets if x > 0)
    losses = -sum(x for x in nets if x < 0)
    return {
        "trades": n,
        "target_first_pct": round(100.0 * sum(int(t["target_hit"]) for t in trades) / n, 2),
        "stop_first_pct": round(100.0 * sum(int(t["stop_hit"]) for t in trades) / n, 2),
        "same_bar_ambiguous_pct": round(100.0 * sum(int(t["ambiguous"]) for t in trades) / n, 2),
        "time_exit_pct": round(100.0 * sum(int(t["time_exit"]) for t in trades) / n, 2),
        "touch_0.30_before_exit_pct": round(100.0 * sum(int(t["touch03_before_exit"]) for t in trades) / n, 2),
        "net_positive_pct": round(100.0 * sum(x > 0 for x in nets) / n, 2),
        "mean_net_per_trade_pct": round(sum(nets) / n, 4),
        "median_net_per_trade_pct": round(float(np.median(nets)), 4),
        "profit_factor": round(gains / losses, 3) if losses > 0 else None,
        "average_stop_distance_pct": round(sum(float(t["stop_pct"]) for t in trades) / n, 4),
        "average_MFE_60m_pct": round(sum(float(t["MFE_60m_pct"]) for t in trades) / n, 4),
        "average_MAE_60m_pct": round(sum(float(t["MAE_60m_pct"]) for t in trades) / n, 4),
    }


def build_replay_items(signals, market, times):
    items = []
    for s in signals:
        symbol, timestamp = s["symbol"], int(s["time"])
        i = int(np.searchsorted(times[symbol], timestamp))
        if i >= len(market[symbol]) or int(times[symbol][i]) != timestamp:
            continue
        future = market[symbol][i + 1:i + 5]
        if not bars_are_contiguous(future, 4) or int(future[0, 0]) != timestamp + BAR:
            continue
        items.append({"signal": s, "bars": future, "index": i})
    return sorted(items, key=lambda item: (int(item["signal"]["time"]), item["signal"]["symbol"]))


def evaluate_baseline(items, fee_rate=ENTRY_FEE):
    accepted = []
    last_by_symbol = {}
    for item in items:
        s = item["signal"]
        if int(s.get("entry_guard_accepted", 0)) != 1:
            continue
        symbol, timestamp = s["symbol"], int(s["time"])
        previous = last_by_symbol.get(symbol)
        if previous is not None and timestamp - previous < DECISION_COOLDOWN_MS:
            continue
        trade = simulate_decision_trade(item, fee_rate=fee_rate)
        if trade is not None:
            accepted.append(trade)
            last_by_symbol[symbol] = timestamp
    return accepted


def evaluate_candidate(items, market, gate_name, target_pct, fee_rate=ENTRY_FEE):
    accepted = []
    last_by_symbol = {}
    for item in items:
        s, i = item["signal"], item["index"]
        if not shortterm_gate(s, gate_name):
            continue
        symbol, timestamp = s["symbol"], int(s["time"])
        previous = last_by_symbol.get(symbol)
        if previous is not None and timestamp - previous < DECISION_COOLDOWN_MS:
            continue
        trade = simulate_shortterm_trade(s, market[symbol], i, target_pct, fee_rate)
        if trade is not None:
            trade["gate"] = gate_name
            accepted.append(trade)
            last_by_symbol[symbol] = timestamp
    return accepted


def run_shortterm_fix_validation(signals, market, times, data_meta):
    items = build_replay_items(signals, market, times)
    if not items:
        raise RuntimeError("No continuous 60-minute outcomes are available for short-term fix validation.")

    discovery = [x for x in items if DISCOVERY_START_MS <= int(x["signal"]["time"]) < DISCOVERY_END_MS]
    validation = [x for x in items if VALIDATION_START_MS <= int(x["signal"]["time"]) < VALIDATION_END_MS]
    if len(discovery) < 30 or len(validation) < 30:
        raise RuntimeError(f"Insufficient replay sample: discovery={len(discovery)}, validation={len(validation)}")

    base_discovery = evaluate_baseline(discovery)
    base_validation = evaluate_baseline(validation)

    candidates = []
    for gate_name in SHORTTERM_GATES:
        for target_pct in SHORTTERM_TARGETS:
            trades = evaluate_candidate(discovery, market, gate_name, target_pct, ENTRY_FEE)
            metrics = shortterm_summary(trades)
            if metrics["trades"] >= 30:
                sample = int(metrics["trades"])
                mean_net = float(metrics["mean_net_per_trade_pct"])
                pf = float(metrics.get("profit_factor") or 0.0)
                score = mean_net * math.sqrt(sample / (sample + 75.0))
                candidates.append({
                    "gate": gate_name, "target_pct": target_pct, "discovery": metrics,
                    "selection_score": round(score, 6), "profit_factor": pf,
                })

    candidates.sort(key=lambda x: (x["selection_score"], x["profit_factor"], x["discovery"]["trades"]), reverse=True)
    selected = candidates[0] if candidates else None

    report = {
        "strategy": "Existing V2.9.0 technical scanner plus isolated short-term confirmation/exit layer",
        "model_usage": "NONE — deterministic technical indicators and price/volume rules only",
        "market": "Binance USD-M USDT perpetual futures",
        "timeframe": "15m signal; 60m maximum holding period",
        "universe": "Top 500 by trailing 24h quote volume as of 2025-12-31 UTC; fixed before 2026 replay",
        "universe_data": data_meta,
        "execution": {
            "entry": "Next 15m open proxy; drift <=0.20%; adverse 0.05% entry slippage",
            "exit": "Target/structural stop or fourth 15m close; same-bar target+stop is stop-first",
            "primary_fee": "0.075% per side",
            "fee_sensitivity": "0.10% per side",
            "adverse_slippage": "0.05% per side",
            "funding": "Excluded",
        },
        "sample_counts": {
            "evaluable_signals": len(items),
            "discovery_signals": len(discovery),
            "validation_signals": len(validation),
        },
        "baseline": {
            "discovery": shortterm_summary(base_discovery),
            "validation": shortterm_summary(base_validation),
        },
        "candidate_search": candidates,
        "selected_configuration": selected,
        "validation_result": None,
        "four_holdout_windows": {},
        "fee_sensitivity_0_10_percent_per_side": {},
        "limitations": [
            "Point-in-time universe is anchored to December 2025; symbols listed after 2025-12-31 are excluded.",
            "15m OHLC cannot prove intrabar ordering; same-bar target/stop is scored stop-first.",
            "Next 15m open is a candle proxy, not a verified order-book fill; spread/market impact are excluded.",
            "Per-symbol cooldown only; no five-slot capital-weighted portfolio, funding, liquidation or cross-coin correlation simulation.",
            "Research-only branch; production APK and live trading source are not modified.",
        ],
    }

    trade_rows = []
    trade_rows.extend({"cohort": "DISCOVERY_BASELINE", **trade} for trade in base_discovery)
    trade_rows.extend({"cohort": "VALIDATION_BASELINE", **trade} for trade in base_validation)

    if selected is not None:
        gate_name = selected["gate"]
        target_pct = float(selected["target_pct"])
        selected_validation = evaluate_candidate(validation, market, gate_name, target_pct, ENTRY_FEE)
        report["validation_result"] = shortterm_summary(selected_validation)
        report["validation_result"]["configuration"] = {"gate": gate_name, "target_pct": target_pct}
        trade_rows.extend({"cohort": "VALIDATION_CANDIDATE", **trade} for trade in selected_validation)

        for test_name, start_ms, end_ms in TEST_WINDOWS:
            cohort = [x for x in items if start_ms <= int(x["signal"]["time"]) < end_ms]
            baseline = evaluate_baseline(cohort, ENTRY_FEE)
            candidate = evaluate_candidate(cohort, market, gate_name, target_pct, ENTRY_FEE)
            high_fee_candidate = evaluate_candidate(cohort, market, gate_name, target_pct, 0.001)
            report["four_holdout_windows"][test_name] = {
                "baseline": shortterm_summary(baseline),
                "candidate": shortterm_summary(candidate),
            }
            report["fee_sensitivity_0_10_percent_per_side"][test_name] = shortterm_summary(high_fee_candidate)
            trade_rows.extend({"cohort": f"{test_name}_BASELINE", **trade} for trade in baseline)
            trade_rows.extend({"cohort": f"{test_name}_CANDIDATE", **trade} for trade in candidate)

    if selected is None:
        report["decision"] = "NO CANDIDATE REACHED THE 30-TRADE DISCOVERY MINIMUM"
    else:
        validation_metrics = report["validation_result"]
        holdouts = [value["candidate"] for value in report["four_holdout_windows"].values()]
        checks = [
            validation_metrics.get("trades", 0) >= 30,
            (validation_metrics.get("mean_net_per_trade_pct") or -999) > 0,
            (validation_metrics.get("profit_factor") or 0) > 1.0,
        ]
        checks += [
            m.get("trades", 0) >= 20
            and (m.get("mean_net_per_trade_pct") or -999) > 0
            and (m.get("profit_factor") or 0) > 1.0
            for m in holdouts
        ]
        report["decision"] = (
            "VALIDATED FOR FURTHER PAPER TESTING ONLY"
            if all(checks) else "NOT VALIDATED — DO NOT PROMOTE TO APK/LIVE"
        )

    report["promotion_gate"] = (
        "Positive mean net trade and PF > 1.0 in validation and every holdout; "
        "minimum 30 validation trades and 20 trades per holdout."
    )

    (OUT / "v2.9.0-usdm-shortterm-nonml-fix-summary.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    if trade_rows:
        columns = list(dict.fromkeys(key for row in trade_rows for key in row))
        with (OUT / "v2.9.0-usdm-shortterm-nonml-fix-trades.csv").open(
            "w", newline="", encoding="utf-8"
        ) as handle:
            writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(trade_rows)

    md = [
        "# SPLED V2.9.0 — Short-term technical-only fix validation", "",
        f"- **Decision:** {report['decision']}",
        "- ML/model usage: NONE; deterministic technical indicators and price/volume rules only.",
        "- Production source/APK: unchanged; isolated research branch only.",
        "- Universe: point-in-time top 500 by trailing 24h quote volume at 2025-12-31 UTC.",
        "- Signals: existing technical scanner; 15m bars; maximum 60m holding period.",
        "- Primary costs: 0.075% fee per side + 0.05% adverse slippage per side.",
        "- Fee sensitivity: 0.10% fee per side; funding and market impact excluded.", "",
        "## Correctness and data-integrity controls", "",
        "- A signal is rejected if its 280-hour indicator history contains missing 15m bars.",
        "- A trade is rejected if any of the next four 15m bars are missing or non-contiguous.",
        "- Short stop distance is measured from entry price (corrected denominator).",
        "- The signal layer keeps the original EMA/RSI/MACD/ATR/volume/BTC-regime technical methods.",
        "- Candidate entry confirmation adds multi-timeframe alignment, candle body/close position, ATR 0.80%-2.00% (the existing scanner's 0.80% floor is retained), bounded volume, directional 24h change and a BTC opposing-regime veto.",
        "- BREAKOUT_CONFIRM additionally requires a close beyond the previous eight-bar high/low.",
        "- Candidate stop: prior 12-bar structural extreme plus 0.10 ATR; reject stop width outside 0.25%-0.90%.",
        "- Candidate target is selected from 0.50%-0.80% using discovery data only, then frozen.", "",
        "## Baseline (existing engine, after 60m per-symbol cooldown)", "",
        f"- Jan-Feb discovery: {json.dumps(report['baseline']['discovery'], sort_keys=True)}",
        f"- Mar-Apr validation: {json.dumps(report['baseline']['validation'], sort_keys=True)}", "",
        "## Candidate search — Jan-Feb discovery only", "",
        "| Gate | Target | Trades | Mean net/trade | PF | Selection score |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for candidate in candidates:
        m = candidate["discovery"]
        md.append(
            f"| {candidate['gate']} | {candidate['target_pct']:.2f}% | {m['trades']} | "
            f"{m['mean_net_per_trade_pct']}% | {m.get('profit_factor')} | {candidate['selection_score']} |"
        )
    md += [
        "", "## Frozen candidate — Mar-Apr validation", "",
        f"- Selected configuration: {json.dumps(selected, sort_keys=True) if selected else 'NONE'}",
        f"- Validation result: {json.dumps(report['validation_result'], sort_keys=True)}", "",
        "## Independent holdout windows", "",
        "| Window | Cohort | Trades | Target first | Stop first | Time exit | +0.30% before exit | Net-positive | Mean net | PF |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for window, results in report["four_holdout_windows"].items():
        for name in ("baseline", "candidate"):
            m = results[name]
            md.append(
                f"| {window} | {name} | {m.get('trades', 0)} | {m.get('target_first_pct', '—')}% | "
                f"{m.get('stop_first_pct', '—')}% | {m.get('time_exit_pct', '—')}% | "
                f"{m.get('touch_0.30_before_exit_pct', '—')}% | {m.get('net_positive_pct', '—')}% | "
                f"{m.get('mean_net_per_trade_pct', '—')}% | {m.get('profit_factor', '—')} |"
            )
    md += [
        "", "## Conservative fee sensitivity — 0.10% per side", "",
        "| Window | Trades | Mean net/trade | PF |",
        "|---|---:|---:|---:|",
    ]
    for window, m in report["fee_sensitivity_0_10_percent_per_side"].items():
        md.append(
            f"| {window} | {m.get('trades', 0)} | {m.get('mean_net_per_trade_pct', '—')}% | "
            f"{m.get('profit_factor', '—')} |"
        )
    md += ["", "## Limitations", ""]
    md.extend(f"- {item}" for item in report["limitations"])
    md += ["", "## Final decision", "", f"**{report['decision']}**", ""]
    (OUT / "v2.9.0-usdm-shortterm-nonml-fix-summary.md").write_text(
        "\n".join(md), encoding="utf-8"
    )
    print("\n".join(md), flush=True)
    return report, trade_rows


def main():
    # No Kotlin model extraction, model asset loading or ML inference.
    symbols = symbols_from_bucket()
    print("Binance USD-M perpetual archive symbols:", len(symbols), flush=True)

    # Point-in-time universe: trailing 24h quote volume at 2025-12-31, before 2026 outcomes.
    dec25 = {}
    with cf.ThreadPoolExecutor(max_workers=16) as executor:
        futures = {executor.submit(fetch_month, sym, "2025-12"): sym for sym in symbols}
        for future in cf.as_completed(futures):
            sym = futures[future]
            try:
                rows, ok = future.result()
                if len(rows):
                    dec25[sym] = rows
            except Exception as exc:
                print(f"Universe fetch skipped {sym}: {str(exc)[:120]}", flush=True)

    eligible = []
    for sym, rows in dec25.items():
        if len(rows) < 96 or not np.all(np.diff(rows[-96:, 0]) == BAR):
            continue
        quote_volume_24h = float(np.sum(rows[-96:, 6]))
        if quote_volume_24h >= MIN_QV:
            eligible.append((quote_volume_24h, sym))
    eligible.sort(reverse=True)
    selected = [sym for _, sym in eligible[:MAX_PAIRS]]
    if len(selected) < 30:
        raise RuntimeError(f"Too few 2025-12-31 eligible USDT-M symbols: {len(selected)}")
    print("Point-in-time eligible symbols selected:", len(selected), flush=True)

    # November/December 2025 provide indicator warm-up; replay data covers all 2026 windows.
    checksum_count = 0
    missing = {}
    fetched = {}
    tasks = [(sym, "2025-11") for sym in selected]
    tasks += [(sym, f"2026-{month:02d}") for sym in selected for month in range(1, 12)]
    with cf.ThreadPoolExecutor(max_workers=16) as executor:
        futures = {executor.submit(fetch_month, sym, month): (sym, month) for sym, month in tasks}
        for future in cf.as_completed(futures):
            sym, month = futures[future]
            try:
                rows, ok = future.result()
                fetched.setdefault(sym, []).append(rows)
                checksum_count += int(ok)
            except Exception as exc:
                missing.setdefault(sym, []).append(f"{month}:{str(exc)[:100]}")

    market = {}
    for sym in selected:
        chunks = [dec25[sym]] + fetched.get(sym, [])
        nonempty = [chunk for chunk in chunks if len(chunk)]
        if not nonempty:
            continue
        rows = np.vstack(nonempty)
        rows = rows[np.argsort(rows[:, 0])]
        rows = rows[np.concatenate(([True], np.diff(rows[:, 0]) > 0))]
        market[sym] = rows
    del dec25, fetched

    if len(market) < 30:
        raise RuntimeError(f"Too few symbols retained after archive validation: {len(market)}")
    btc = market.get("BTCUSDT")
    if btc is None:
        raise RuntimeError("BTCUSDT not present in the point-in-time universe.")
    data_meta = {
        "symbols_available_at_2025_12_31": len(symbols),
        "selected_by_december_31_quote_volume": len(selected),
        "loaded_symbols": len(market),
        "verified_archive_month_checksums": checksum_count,
        "symbols_with_missing_months": len(missing),
        "missing_month_examples": dict(list(missing.items())[:10]),
    }
    print("Archive integrity:", json.dumps(data_meta, sort_keys=True), flush=True)

    btc_times = btc[:, 0].astype(np.int64)
    all_times = sorted(set(
        int(t)
        for rows in market.values()
        for t in rows[(rows[:, 0] >= START) & (rows[:, 0] < END), 0]
        if any(start <= int(t) < end for start, end in SCAN_WINDOWS)
    ))
    prefix_volume = {
        sym: np.concatenate(([0.0], np.cumsum(rows[:, 6])))
        for sym, rows in market.items()
    }
    times = {sym: rows[:, 0].astype(np.int64) for sym, rows in market.items()}
    signals = []

    for snapshot_index, timestamp in enumerate(all_times):
        ranked = []
        for sym, rows in market.items():
            ts = times[sym]
            i = int(np.searchsorted(ts, timestamp))
            if i >= len(ts) or int(ts[i]) != timestamp or i < 1120:
                continue
            history = ts[i - 1120:i + 1]
            if len(history) != 1121 or not np.all(np.diff(history) == BAR):
                continue
            if int(ts[i] - ts[i - 96]) != 96 * BAR:
                continue
            quote_volume = float(prefix_volume[sym][i + 1] - prefix_volume[sym][i - 95])
            if quote_volume < MIN_QV:
                continue
            previous_close = float(rows[i - 96, 4])
            last_close = float(rows[i, 4])
            if previous_close <= 0:
                continue
            change_24h = (last_close / previous_close - 1.0) * 100.0
            rank = abs(change_24h) * 0.70 + math.log1p(quote_volume) * 0.30
            ranked.append((rank, sym, i, change_24h))
        ranked.sort(reverse=True)
        deep = ranked[:TOP_ANALYSE]

        btc_index = int(np.searchsorted(btc_times, timestamp))
        btc_trend = "UNKNOWN"
        if btc_index < len(btc_times) and int(btc_times[btc_index]) == timestamp and btc_index >= 1120:
            btc_history = btc_times[btc_index - 1120:btc_index + 1]
            if len(btc_history) == 1121 and np.all(np.diff(btc_history) == BAR):
                hidx = close_indices(btc_index, timestamp, 3600000, 4, 80)
                if hidx[0] >= 0:
                    h = btc[hidx, 4].tolist()
                    ema_fast, ema_slow = ema(h, 9), ema(h, 21)
                    if ema_fast > ema_slow * 1.001:
                        btc_trend = "BULL"
                    elif ema_fast < ema_slow * 0.999:
                        btc_trend = "BEAR"
                    else:
                        btc_trend = "SIDEWAYS"

        viable = []
        for _, sym, i, change_24h in deep:
            candidate = signal(market[sym], i, sym, change_24h, btc_trend)
            if candidate is not None:
                viable.append(candidate)
        viable.sort(key=lambda row: row["score"], reverse=True)
        for candidate in viable[:TOP_DISPLAY]:
            sym = candidate["symbol"]
            i = int(np.searchsorted(times[sym], timestamp))
            event = outcome(candidate, market[sym], i)
            if event is not None:
                signals.append(event)
        if snapshot_index and snapshot_index % 500 == 0:
            print(f"Replay snapshots {snapshot_index}/{len(all_times)}; signals={len(signals)}", flush=True)

    if not signals:
        raise RuntimeError("No evaluable signals from point-in-time replay; refusing to invent statistics.")
    print(f"Continuous evaluable scanner signals: {len(signals)}", flush=True)
    run_shortterm_fix_validation(signals, market, times, data_meta)


if __name__ == "__main__":
    import urllib.error
    main()
