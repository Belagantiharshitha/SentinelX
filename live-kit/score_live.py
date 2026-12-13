"""Score a live SentinelX red-team exercise against the attackers' and users' ground-truth log.

Usage:
    python -I score_live.py <sentinelx.db> <ground_truth.csv> <out-dir>

ground_truth.csv (one row per session; times in IST as written on the sheet, converted to UTC here):
    run_id,kind,scenario,actor,target_email,start_ist,end_ist,source_ip,tool,notes
    kind      = attack | benign
    scenario  = brute_force | credential_stuffing | account_takeover | impossible_travel |
                session_hijacking | high_value_transfer | low_and_slow | status_tampering |
                benign_normal | benign_new_device | benign_travel | benign_typo
    start_ist / end_ist = "2027-01-20 14:05:00"

A session is ALERTED if, between its start and 10 minutes after its end, any event on the target
account matched a rule, scored above 100 (left Safe), or an incident was opened. It is ENFORCED if
any event scored above 160 (High/Critical) or the account was locked. Time-to-detect is measured
from the session start to the first alerting event.
"""
import sys, os, math, sqlite3
import pandas as pd

db_path, gt_path, out = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(out, exist_ok=True)
con = sqlite3.connect(db_path)
acc = pd.read_sql("select id, email from accounts", con)
ev = pd.read_sql("select account_id, event_type, timestamp, ip_address, risk_contribution, detected_attack_type from events", con,
                 parse_dates=["timestamp"])
inc = pd.read_sql("select account_id, attack_type, severity, created_at from incidents", con, parse_dates=["created_at"])
gt = pd.read_csv(gt_path)
IST = pd.Timedelta(hours=5, minutes=30)
gt["start"] = pd.to_datetime(gt["start_ist"]) - IST
gt["end"] = pd.to_datetime(gt["end_ist"]) - IST
gt = gt.merge(acc, left_on="target_email", right_on="email", how="left")
missing = gt[gt["id"].isna()]
if len(missing):
    print("WARNING: unknown target_email in rows:", list(missing["run_id"]))
gt = gt[gt["id"].notna()]

def wilson(k, n, z=1.96):
    if n == 0: return (float("nan"), float("nan"))
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (c - h, c + h)

rows = []
for _, s in gt.iterrows():
    lo, hi = s["start"] - pd.Timedelta(minutes=1), s["end"] + pd.Timedelta(minutes=10)
    e = ev[(ev.account_id == s["id"]) & (ev.timestamp >= lo) & (ev.timestamp <= hi)].sort_values("timestamp")
    i = inc[(inc.account_id == s["id"]) & (inc.created_at >= lo) & (inc.created_at <= hi)]
    flag = (e["detected_attack_type"].fillna("") != "") | (e["risk_contribution"] > 100)
    alerted = bool(flag.any() or len(i))
    enforced = bool((e["risk_contribution"] > 160).any())
    ttd = (e.loc[flag, "timestamp"].min() - s["start"]).total_seconds() if flag.any() else None
    rows.append(dict(run_id=s["run_id"], kind=s["kind"], scenario=s["scenario"], actor=s["actor"], n_events=len(e),
                     alerted=alerted, enforced=enforced, time_to_detect_s=ttd, max_score=e["risk_contribution"].max() if len(e) else None,
                     rules=", ".join(sorted({r for x in e["detected_attack_type"].fillna("") for r in x.split(", ") if r}))))
res = pd.DataFrame(rows)
res.to_csv(os.path.join(out, "live_sessions_scored.csv"), index=False)

summ = []
for sc, g in res.groupby("scenario"):
    k, n = int(g.alerted.sum()), len(g); lo_, hi_ = wilson(k, n)
    summ.append(dict(scenario=sc, kind=g.kind.iloc[0], sessions=n, alerted_pct=100 * k / n, ci95_low=100 * lo_, ci95_high=100 * hi_,
                     enforced_pct=100 * g.enforced.mean(), median_time_to_detect_s=g.time_to_detect_s.median(),
                     sessions_with_no_events=int((g.n_events == 0).sum())))
summ = pd.DataFrame(summ).sort_values(["kind", "scenario"])
summ.to_csv(os.path.join(out, "live_summary.csv"), index=False)

a, b = res[res.kind == "attack"], res[res.kind == "benign"]
tp, fp = int(a.alerted.sum()), int(b.alerted.sum())
prec = tp / (tp + fp) if tp + fp else float("nan"); rec = tp / len(a) if len(a) else float("nan")
overall = dict(attack_sessions=len(a), benign_sessions=len(b), recall=rec, recall_ci=wilson(tp, len(a)),
               precision=prec, f1=2 * prec * rec / (prec + rec) if prec + rec else float("nan"),
               false_positive_rate=fp / len(b) if len(b) else float("nan"), fpr_ci=wilson(fp, len(b)),
               attacks_enforced=a.enforced.mean() if len(a) else float("nan"))
pd.set_option("display.width", 200)
print(summ.round(1).to_string(index=False)); print(overall)
pd.Series(overall).to_json(os.path.join(out, "live_overall.json"), indent=2)
if (res.n_events == 0).any():
    print("NOTE: some sessions produced no events at all - check that the server-side patch is deployed "
          "and that clocks/time zones on the sheet are right.")
