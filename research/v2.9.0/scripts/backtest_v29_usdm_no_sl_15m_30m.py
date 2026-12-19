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
    sp=max(0.60,min(1.50,ap*1.35))
    target=last*(1.007 if side=="LONG" else 0.993)
    stop=last*(1.0-sp/100.0 if side=="LONG" else 1.0+sp/100.0)
    return {"time":t,"symbol":symbol,"side":side,"score":score,"entry":last,"target":target,"stop":stop,"stop_pct":sp,"atr_pct":ap,"volume_ratio":vr,"rsi":r,"votes":votes}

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
            "touch02_30m_no_sl":int(touch(next30,0.20)),"touch03_30m_no_sl":int(touch(next30,0.30))}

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
      "method":{"requested_analysis":"SL-free favourable price touch; stop-loss is ignored completely for 15m and 30m touch-rate metrics","horizons":"Next 1 completed 15m candle (15m) and next 2 completed 15m candles (maximum 30m), measured from signal close/entry","thresholds":"Gross favourable movement of 0.20% and 0.30%; LONG uses candle High, SHORT uses candle Low","same_candle":"These metrics count whether favourable threshold was touched at any time inside the horizon; no SL/target ordering is relevant","legacy_comparison":"Original 60m stop-aware metrics are retained only as a reference and are not the requested SL-free result","duplicate_signals":"Repeated per-15m scanner outputs are included; no per-symbol cooldown","costs":"Gross touches exclude fees, slippage and funding; app's estimated round-trip cost is roughly 0.30% before funding/impact"},
      "limits":"15m OHLC cannot prove intrabar order; selected universe is biased toward symbols with November archive and highest November-end 24h volume; scanner 24h tickers are approximated from rolling 15m candles."
    }
    (OUT/"v2.9.0-usdm-no-sl-15m-30m-summary.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    cols=list(signals[0])
    with (OUT/"v2.9.0-usdm-no-sl-15m-30m-outcomes.csv").open("w",newline="",encoding="utf-8") as f:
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
    (OUT/"v2.9.0-usdm-no-sl-15m-30m-summary.md").write_text("\n".join(md),encoding="utf-8")
    print("\n".join(md),flush=True)

if __name__=="__main__":
    import urllib.error
    main()
