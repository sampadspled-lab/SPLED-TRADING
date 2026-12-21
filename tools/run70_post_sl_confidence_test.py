import argparse,csv,os,json,concurrent.futures,bisect
from datetime import datetime,timezone,timedelta
import run70_historical_replay as base
import run70_liquidity_intelligence as liq
M=60000; H=1440*M; BUCKETS=[5,10,15,30,60,120,240,480,720,1440]
def one(e,rows,times):
 ts=e["ts"];i=bisect.bisect_right(times,ts)-1
 if i<0 or i+1>=len(rows) or times[-1]<ts+H-2*M:return None
 side=e["side"];entry=e["entry"];stop=entry*(1-e["stop_pct"]/100 if side=="LONG" else 1+e["stop_pct"]/100)
 p=entry*(1.003 if side=="LONG" else .997);tar=entry*(1.007 if side=="LONG" else .993)
 sl=None;rec=None;rtar=None;pre=False;pret=False
 for j in range(i+1,len(rows)):
  elapsed=(times[j]-ts)//M
  if elapsed>1440:break
  r=rows[j];s=r[3]<=stop if side=="LONG" else r[2]>=stop
  f=r[2]>=p if side=="LONG" else r[3]<=p
  t=r[2]>=tar if side=="LONG" else r[3]<=tar
  if sl is None:
   if s:sl=elapsed;continue
   if f:pre=True
   if t:pret=True;break
  else:
   if f and rec is None:rec=elapsed-sl
   if t and rtar is None:rtar=elapsed-sl
 x={"sl_first":sl is not None and not pret,"touch03_before_sl":pre,"target_before_sl":pret,"post_sl_recovery_min":rec,"post_sl_target_min":rtar}
 for b in BUCKETS:x[f"r{b}"]=rec is not None and rec<=b;x[f"t{b}"]=rtar is not None and rtar<=b
 return x
def summ(rs,label):
 n=len(rs);sl=[x for x in rs if x["sl_first"]];pct=lambda a,d:round(a*100/d,2) if d else 0
 o={"cohort":label,"signals":n,"plus_0_30_before_sl":sum(x["touch03_before_sl"] for x in rs),"plus_0_30_before_sl_pct":pct(sum(x["touch03_before_sl"] for x in rs),n),"target_before_sl":sum(x["target_before_sl"] for x in rs),"target_before_sl_pct":pct(sum(x["target_before_sl"] for x in rs),n),"sl_first":len(sl),"sl_first_pct":pct(len(sl),n)}
 for b in BUCKETS:
  a=sum(x[f"r{b}"] for x in sl);t=sum(x[f"t{b}"] for x in sl);o[f"post_sl_03_{b}m"]=a;o[f"post_sl_03_{b}m_pct"]=pct(a,len(sl));o[f"post_sl_target_{b}m"]=t;o[f"post_sl_target_{b}m_pct"]=pct(t,len(sl))
 return o
def main():
 p=argparse.ArgumentParser();p.add_argument("--days",type=int,default=90);p.add_argument("--symbols",type=int,default=25);p.add_argument("--top-signals",type=int,default=7);p.add_argument("--output",default="post_sl_report");a=p.parse_args();os.makedirs(a.output,exist_ok=True)
 d=datetime.now(timezone.utc).date();end=int(datetime.combine(d-timedelta(days=1),datetime.max.time(),timezone.utc).timestamp()*1000);end=(end//base.INTERVAL_MS)*base.INTERVAL_MS+base.INTERVAL_MS-1;start=end-a.days*86400000;dec=end-H
 syms,_,_=base.load_universe(a.symbols);data={}
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
  fs={ex.submit(base.fetch_15m,s,start-15*86400000,end):s for s in syms}
  for f in concurrent.futures.as_completed(fs):
   s=fs[f]
   try:data[s]=f.result()
   except Exception as e:print("skip15",s,e,flush=True)
 syms=[s for s in syms if s in data and len(data[s])>=120];events=liq.generate_events(syms,data,start,dec,a.top_signals);active=sorted({e["symbol"] for e in events});mins={}
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
  fs={ex.submit(liq.fetch_1m_history,s,start-7200000,end):s for s in active}
  for f in concurrent.futures.as_completed(fs):
   s=fs[f]
   try:mins[s]=f.result();print("1m",s,len(mins[s]),flush=True)
   except Exception as e:print("skip1m",s,e,flush=True)
 rows=[]
 for e in events:
  m=mins.get(e["symbol"],[]);x=one(e,m,[r[6] for r in m]) if m else None
  if x is not None:rows.append({"time":datetime.fromtimestamp(e["ts"]/1000,timezone.utc).isoformat(),"symbol":e["symbol"],"side":e["side"],"score":e["score"],**x})
 high=[x for x in rows if x["score"]>=88];ss=[summ(rows,"All #70 signals"),summ(high,"Score 88–99/99")]
 with open(a.output+"/summary.json","w") as f:json.dump({"summaries":ss,"score_threshold":88,"window_days":a.days},f,indent=2)
 with open(a.output+"/events.csv","w",newline="") as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]) if rows else ["time"]);w.writeheader();w.writerows(rows)
 with open(a.output+"/report.md","w") as f:
  f.write("# SPLED #70 — post-SL timing + confidence cohort\n\n90-day replay; 1m USD-M bars; 24h forward horizon. High cohort means original #70 score >=88/99. No strategy or APK changes.\n\n")
  f.write("| Metric | All | Score 88–99/99 |\n|---|---:|---:|\n")
  for k in ["signals","plus_0_30_before_sl","plus_0_30_before_sl_pct","target_before_sl","target_before_sl_pct","sl_first","sl_first_pct"]:f.write(f"| {k} | {ss[0][k]} | {ss[1][k]} |\n")
  f.write("\n## +0.30% after SL\n\n| Window | All count (% SL-first) | High-score count (% SL-first) |\n|---|---:|---:|\n")
  for b in BUCKETS:f.write(f"| {b} min | {ss[0][f'post_sl_03_{b}m']} ({ss[0][f'post_sl_03_{b}m_pct']}%) | {ss[1][f'post_sl_03_{b}m']} ({ss[1][f'post_sl_03_{b}m_pct']}%) |\n")
  f.write("\n## +0.70% target retest after SL\n\n| Window | All count (% SL-first) | High-score count (% SL-first) |\n|---|---:|---:|\n")
  for b in BUCKETS:f.write(f"| {b} min | {ss[0][f'post_sl_target_{b}m']} ({ss[0][f'post_sl_target_{b}m_pct']}%) | {ss[1][f'post_sl_target_{b}m']} ({ss[1][f'post_sl_target_{b}m_pct']}%) |\n")
  f.write("\nPost-SL retests are hypothetical after stop exit, not realized profits. Same-minute collisions are treated conservatively as SL first. Event replay, not portfolio P&L; repeated signals separate; OHLC cannot establish tick order. Score is a technical score capped at 99, not a calibrated win probability. This is test-only.\n")
 print(json.dumps(ss,indent=2),flush=True)
if __name__=="__main__":main()
