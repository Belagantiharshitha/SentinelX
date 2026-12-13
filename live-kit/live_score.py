import csv, sqlite3, math, json, datetime as dt
from collections import defaultdict
import os
DB=os.environ.get("SENTINELX_DB", "../Backend/live.db")
def wilson(k,n,z=1.96):
    if n==0: return (float('nan'),float('nan'))
    p=k/n; d=1+z*z/n; c=(p+z*z/(2*n))/d; h=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/d
    return (max(0,c-h),min(1,c+h))
con=sqlite3.connect(DB)
ev=defaultdict(list)
for aid,etype,ts,risk,att,status_ml in con.execute(
    "select account_id,event_type,timestamp,risk_contribution,coalesce(detected_attack_type,''),coalesce(ml_fraud_score,0) from events"):
    ev[aid].append((ts,etype,risk,att,status_ml))
acct_status={aid:s for aid,s in con.execute("select id,account_status from accounts")}
sessions=[]
for r in csv.DictReader(open(os.environ.get("GT_OUT", "live_ground_truth.csv"))):
    if r["kind"]=="error": continue
    aid=int(r["account_id"]); start=r["start"]
    def norm(x): return x.replace("T"," ")[:19]
    s_start=norm(start)
    evs=[e for e in ev[aid] if norm(e[0]) >= s_start]
    alerted=any((e[3]!='' ) or (e[2] is not None and e[2]>100) for e in evs)
    enforced=any((e[2] is not None and e[2]>160) for e in evs) or acct_status.get(aid) in ("Verification Required","Locked")
    maxrisk=max([e[2] for e in evs] + [0])
    rules=sorted({x for e in evs for x in e[3].split(", ") if x})
    sessions.append(dict(kind=r["kind"],scenario=r["scenario"],aid=aid,alerted=alerted,enforced=enforced,
                         maxrisk=maxrisk,rules=rules,status=acct_status.get(aid),params=r["params"],nevents=len(evs)))
# per-scenario
order=["benign_normal","benign_typo","benign_new_device","benign_travel","brute_force","credential_stuffing",
       "account_takeover","impossible_travel","session_hijacking","high_value_transfer","low_and_slow","status_tampering"]
print(f"{'scenario':22s} {'kind':7s} {'n':>3s} {'alert%':>7s} {'95% CI':>13s} {'enf%':>6s} top-rules")
summ=[]
for sc in order:
    g=[s for s in sessions if s["scenario"]==sc]
    if not g: continue
    n=len(g); k=sum(s["alerted"] for s in g); lo,hi=wilson(k,n)
    enf=sum(s["enforced"] for s in g)/n*100
    rc=defaultdict(int)
    for s in g:
        for r in s["rules"]: rc[r]+=1
    top=", ".join(f"{r}:{c}" for r,c in sorted(rc.items(),key=lambda x:-x[1])[:3])
    print(f"{sc:22s} {g[0]['kind']:7s} {n:3d} {k/n*100:6.1f}% [{lo*100:4.1f},{hi*100:5.1f}] {enf:5.1f}% {top}")
    summ.append(dict(scenario=sc,kind=g[0]["kind"],n=n,alert=k/n,ci_lo=lo,ci_hi=hi,enforce=enf/100,top=top))
att=[s for s in sessions if s["kind"]=="attack"]; ben=[s for s in sessions if s["kind"]=="benign"]
tp=sum(s["alerted"] for s in att); fp=sum(s["alerted"] for s in ben)
prec=tp/(tp+fp) if tp+fp else float('nan'); rec=tp/len(att)
ben_ord=[s for s in ben if s["scenario"]=="benign_normal"]
overall=dict(attack_sessions=len(att),benign_sessions=len(ben),recall=rec,recall_ci=wilson(tp,len(att)),
             precision=prec,f1=2*prec*rec/(prec+rec),
             fpr_all=fp/len(ben),fpr_all_ci=wilson(fp,len(ben)),
             fpr_normal=sum(s["alerted"] for s in ben_ord)/len(ben_ord),fpr_normal_ci=wilson(sum(s["alerted"] for s in ben_ord),len(ben_ord)),
             attacks_enforced=sum(s["enforced"] for s in att)/len(att))
print("\nOVERALL", json.dumps({k:(round(v,3) if isinstance(v,float) else v) for k,v in overall.items()},default=lambda x:[round(y,3) for y in x]))
# enforcement gap: ATO/stuffing where cracked login accepted despite detection
json.dump({"sessions":sessions,"summary":summ,"overall":overall},open(os.environ.get("RESULTS_OUT","live_results.json"),"w"),default=str,indent=1)
