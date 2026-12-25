#!/usr/bin/env python3
import csv, io, json, math, os, zipfile
from datetime import datetime, timezone
from pathlib import Path
import requests

REPO = "sampadspled-lab/SPLED-TRADING"
ARTIFACT_ID = 17845199889
OUT = Path("reports")
OUT.mkdir(exist_ok=True)

def truth(v):
    return str(v).strip().lower() in ("true", "1", "yes")

def num(row, key):
    return float(row[key])

def wilson(x, n, z=1.96):
    if not n: return [None, None]
    p=x/n; den=1+z*z/n
    c=(p+z*z/(2*n))/den
    s=z*math.sqrt((p*(1-p)/n)+(z*z/(4*n*n)))/den
    return [round((c-s)*100,2),round((c+s)*100,2)]

def metric(rows, label, prefix="A_BASELINE"):
    n=len(rows); types=[r[f"{prefix}_exit_type"] for r in rows]
    touch=sum(truth(r[f"{prefix}_touch03_before_exit"]) for r in rows)
    target=sum(t=="TARGET" for t in types); sl=sum(t=="ORIGINAL_SL" for t in types)
    net=[num(r,f"{prefix}_net_return_pct") for r in rows]
    rs=[num(r,f"{prefix}_net_R") for r in rows]
    pos=sum(x for x in rs if x>0); neg=abs(sum(x for x in rs if x<0))
    return {
      "variant":label,"signals":n,
      "touch_0_3_before_exit":touch,
      "touch_0_3_before_exit_pct":round(100*touch/n,2) if n else None,
      "touch_0_3_wilson_95ci_pct":wilson(touch,n),
      "target_hit":target,"target_hit_pct":round(100*target/n,2) if n else None,
      "full_stop_loss":sl,"full_stop_loss_pct":round(100*sl/n,2) if n else None,
      "mean_net_return_pct":round(sum(net)/n,4) if n else None,
      "mean_net_R":round(sum(rs)/n,4) if n else None,
      "profit_factor_net_R":round(pos/neg,4) if neg else None
    }

def main():
    token=os.environ.get("GH_TOKEN")
    if not token: raise RuntimeError("GH_TOKEN missing")
    url=f"https://api.github.com/repos/{REPO}/actions/artifacts/{ARTIFACT_ID}/zip"
    r=requests.get(url,headers={"Authorization":f"Bearer {token}","Accept":"application/vnd.github+json"},timeout=120)
    r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        name=next((x for x in z.namelist() if x.endswith("signals_with_variants.csv")),None)
        if not name: raise RuntimeError("Source signals CSV missing")
        rows=list(csv.DictReader(io.TextIOWrapper(z.open(name),encoding="utf-8")))
    if len(rows)!=418: raise RuntimeError(f"Expected 418 candidates, got {len(rows)}")

    B=[x for x in rows if num(x,"stop_atr_ratio")>=0.90]
    NEW=[]
    for x in rows:
        close_min=min(num(x,"confirmation_1_close_location"),num(x,"confirmation_2_close_location"))
        accepted=(num(x,"stop_atr_ratio")>=0.90 and close_min>=0.40 and num(x,"reclaim_extension_atr")>=0.40)
        x["REFINED_TEST_B_ACCEPTED"]=str(accepted).lower()
        if accepted:
            if x["A_BASELINE_exit_type"]!=x["B_STOP_ATR_090_exit_type"]: raise RuntimeError("A/B exit mismatch")
            if x["A_BASELINE_touch03_before_exit"]!=x["B_STOP_ATR_090_touch03_before_exit"]: raise RuntimeError("A/B touch mismatch")
            NEW.append(x)

    def dt(x): return datetime.fromtimestamp(int(x["entry_time"])/1000,tz=timezone.utc)
    cal=[x for x in rows if dt(x)<datetime(2026,11,1,tzinfo=timezone.utc)]
    val=[x for x in rows if dt(x)>=datetime(2026,11,1,tzinfo=timezone.utc)]
    metrics={
      "A_BASELINE_ALL_418":metric(rows,"A_BASELINE_ALL_418"),
      "B_STOP_ATR_GE_0_90":metric(B,"B_STOP_ATR_GE_0_90"),
      "REFINED_B_PLUS_CLOSE_LOC_0_40_AND_RECLAIM_0_40_ATR":metric(NEW,"REFINED_B_PLUS_CLOSE_AND_RECLAIM"),
      "B_CALIBRATION_SEP02_OCT31":metric([x for x in B if x in cal],"B_CALIBRATION"),
      "REFINED_CALIBRATION_SEP02_OCT31":metric([x for x in NEW if x in cal],"REFINED_CALIBRATION"),
      "B_DIAGNOSTIC_NOV01_DEC07":metric([x for x in B if x in val],"B_DIAGNOSTIC"),
      "REFINED_DIAGNOSTIC_NOV01_DEC07":metric([x for x in NEW if x in val],"REFINED_DIAGNOSTIC")
    }
    monthly={}
    for m in ("2026-09","2026-10","2026-11","2026-12"):
        sub=[x for x in NEW if dt(x).strftime("%Y-%m")==m]
        monthly[m]=metric(sub,"REFINED_"+m)
    report={
      "title":"SPLED Test B refinement - confirmation close location and reclaim extension",
      "source_run":51779434888,"source_artifact_id":ARTIFACT_ID,
      "candidate_count":len(rows),"test_b_signal_count":len(B),"refined_signal_count":len(NEW),
      "rule":{
        "base":"Test B: structural stop distance / ATR14 >= 0.90",
        "added_1":"Both confirmation candles have close-location >= 0.40",
        "added_2":"Second-confirmation reclaim extension >= 0.40 ATR",
        "features_available_before_entry":True,
        "stop_target_exit_rules_unchanged":True
      },
      "metrics":metrics,"refined_monthly":monthly,
      "time_split":{
        "calibration_utc":"2026-09-02 to 2026-11-01 exclusive",
        "diagnostic_utc":"2026-11-01 to 2026-12-08 exclusive",
        "caveat":"Thresholds were selected on the calibration slice. The later slice is a chronological diagnostic, not pristine untouched OOS, because broader exploratory research inspected the full historical replay."
      },
      "caveats":[
        "Exact frozen 185-symbol candidate list; only 114 symbols had complete continuous history.",
        "Binance USD-M 1m OHLCV; entry approximated by next-minute open after two confirmation candles.",
        "Conservative same-candle rule: stop is assumed first when stop and target both fall inside one 1m candle.",
        "0.3% touch counted only before the modeled exit.",
        "Fees assumed 0.075% each side and slippage 0.020% each side.",
        "Per-signal analysis only; concurrent positions, collateral, portfolio risk gates, and daily loss limits are not simulated.",
        "Frozen universe is not point-in-time historical and may contain survivorship bias.",
        "No production source, APK, or trading execution code changed."
      ]
    }
    (OUT/"summary.json").write_text(json.dumps(report,indent=2))
    with (OUT/"signals_with_refined_filter.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0].keys()));w.writeheader();w.writerows(rows)
    with (OUT/"metrics.csv").open("w",newline="") as f:
        keys=list(next(iter(metrics.values())).keys());w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(metrics.values())
    print("REFINED_TEST_RESULT",json.dumps({"baseline":metrics["A_BASELINE_ALL_418"],"test_b":metrics["B_STOP_ATR_GE_0_90"],"refined":metrics["REFINED_B_PLUS_CLOSE_LOC_0_40_AND_RECLAIM_0_40_ATR"],"validation_b":metrics["B_DIAGNOSTIC_NOV01_DEC07"],"validation_refined":metrics["REFINED_DIAGNOSTIC_NOV01_DEC07"]}),flush=True)

if __name__=="__main__":
    main()
