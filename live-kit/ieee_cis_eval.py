"""Evaluate SentinelX's anomaly layer on real transactions: IEEE-CIS Fraud Detection (Vesta, Kaggle).

Download from https://www.kaggle.com/c/ieee-fraud-detection/data (free account, accept the rules):
    train_transaction.csv, train_identity.csv
Usage:
    python -I ieee_cis_eval.py <dir-with-csvs> <out-dir> [--nrows N]

What it does
  * Builds the SentinelX behavioural features from real transactions. A customer is approximated by the
    usual proxy card1+addr1+P_emaildomain. Features: hour, weekday, amount, known device, known
    location (addr1/addr2), amount in the previous hour, transactions in the previous 5 minutes,
    amount z-score against the customer's own history.
  * Splits by time (first 80% train, last 20% test), as a deployment would.
  * Trains on legitimate training transactions only (unsupervised, like SentinelX).
  * Compares: SentinelX configuration (Isolation Forest, 100 trees, contamination 0.1),
    Isolation Forest on all features, Local Outlier Factor, and an amount-only threshold baseline.
  * Reports ROC-AUC, PR-AUC, and precision / recall / F1 / false-positive rate at SentinelX's operating
    point (fraud score A > 0.5, i.e. the 30-point step) and at the kill switch (A > 0.9),
    with 95% bootstrap confidence intervals.
"""
import sys, os, json, argparse
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.neighbors import LocalOutlierFactor
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import roc_auc_score, average_precision_score

ap = argparse.ArgumentParser()
ap.add_argument("data"); ap.add_argument("out"); ap.add_argument("--nrows", type=int, default=None)
a = ap.parse_args()
os.makedirs(a.out, exist_ok=True)
rng = np.random.default_rng(42)

tx = pd.read_csv(os.path.join(a.data, "train_transaction.csv"), nrows=a.nrows,
                 usecols=["TransactionID", "isFraud", "TransactionDT", "TransactionAmt", "card1", "addr1", "addr2", "P_emaildomain"])
idf = pd.read_csv(os.path.join(a.data, "train_identity.csv"), usecols=["TransactionID", "DeviceType", "DeviceInfo"])
df = tx.merge(idf, on="TransactionID", how="left").sort_values("TransactionDT").reset_index(drop=True)
df["uid"] = df["card1"].astype(str) + "_" + df["addr1"].astype(str) + "_" + df["P_emaildomain"].astype(str)
df["device"] = df["DeviceInfo"].fillna(df["DeviceType"]).fillna("unknown")
df["loc"] = df["addr1"].astype(str) + "_" + df["addr2"].astype(str)
t = df["TransactionDT"].astype(float)                       # seconds from an undisclosed reference
df["hour_of_day"] = (t // 3600) % 24
df["day_of_week"] = (t // 86400) % 7
df["transaction_amount"] = df["TransactionAmt"].astype(float)

# per-customer history features, computed only from that customer's earlier transactions
g = df.groupby("uid", sort=False)
first_dev = g["device"].transform(lambda s: s.where(s != "unknown").ffill().shift(1))
df["is_known_device"] = ((df["device"] == first_dev) | (df["device"] == "unknown")).astype(int)
prev_locs = g["loc"].transform(lambda s: s.shift(1))
df["is_known_location"] = ((df["loc"] == g["loc"].transform("first")) | prev_locs.isna()).astype(int)
cnt = g.cumcount()
mean_prev = g["transaction_amount"].transform(lambda s: s.shift(1).expanding().mean())
std_prev = g["transaction_amount"].transform(lambda s: s.shift(1).expanding().std())
df["amount_z_score"] = ((df["transaction_amount"] - mean_prev) / std_prev.replace(0, np.nan)).fillna(0).clip(-10, 10)

def window_sum(sub, secs, col):
    tt = sub["TransactionDT"].values; v = sub[col].values if col else np.ones(len(sub))
    cs = np.concatenate([[0], np.cumsum(v)]); lo = np.searchsorted(tt, tt - secs, side="left")
    return pd.Series(cs[np.arange(len(tt)) + 1] - cs[lo], index=sub.index)
df["amount_last_1h"] = pd.concat([window_sum(s, 3600, "transaction_amount") for _, s in g])
df["event_freq_5m"] = pd.concat([window_sum(s, 300, None) for _, s in g])
df["history_len"] = cnt

FEATS = ["hour_of_day", "day_of_week", "is_known_device", "is_known_location", "transaction_amount",
         "amount_last_1h", "event_freq_5m", "amount_z_score"]
df[FEATS] = df[FEATS].astype(float).fillna(0)  # first-ever transactions have no history
cut = int(0.8 * len(df))
train, test = df.iloc[:cut], df.iloc[cut:]
legit = train[train.isFraud == 0]
y = test["isFraud"].values

def to_A(model, X):
    """SentinelX's fraud score: A = clip(0.5 - decision_function)."""
    return np.clip(0.5 - model.decision_function(X), 0, 1)

def metrics_at(y, flag):
    tp = int(((flag == 1) & (y == 1)).sum()); fp = int(((flag == 1) & (y == 0)).sum())
    fn = int(((flag == 0) & (y == 1)).sum()); tn = int(((flag == 0) & (y == 0)).sum())
    p = tp / (tp + fp) if tp + fp else 0.0; r = tp / (tp + fn) if tp + fn else 0.0
    return dict(precision=p, recall=r, f1=2 * p * r / (p + r) if p + r else 0.0, fpr=fp / (fp + tn) if fp + tn else 0.0)

def boot_ci(y, s, fn, n=200):
    vals = []
    for _ in range(n):
        i = rng.integers(0, len(y), len(y))
        if y[i].min() == y[i].max(): continue
        vals.append(fn(y[i], s[i]))
    return [float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))]

results = {}
sc = StandardScaler().fit(legit[FEATS])
Xtr, Xte = sc.transform(legit[FEATS]), sc.transform(test[FEATS])

models_ = {
    "SentinelX IF (100 trees, contamination 0.1)": IsolationForest(n_estimators=100, contamination=0.1, random_state=42),
    "Isolation Forest (300 trees, contamination auto)": IsolationForest(n_estimators=300, random_state=42),
}
for name, m in models_.items():
    m.fit(Xtr); A = to_A(m, Xte); s = -m.decision_function(Xte)
    results[name] = dict(roc_auc=roc_auc_score(y, s), roc_auc_ci=boot_ci(y, s, roc_auc_score),
                         pr_auc=average_precision_score(y, s), pr_auc_ci=boot_ci(y, s, average_precision_score),
                         at_A_gt_0_5=metrics_at(y, (A > 0.5).astype(int)), at_A_gt_0_9=metrics_at(y, (A > 0.9).astype(int)))

sub = rng.choice(len(Xtr), size=min(50000, len(Xtr)), replace=False)
lof = LocalOutlierFactor(n_neighbors=35, novelty=True).fit(Xtr[sub]); s = -lof.decision_function(Xte)
results["Local Outlier Factor (novelty, k=35)"] = dict(roc_auc=roc_auc_score(y, s), roc_auc_ci=boot_ci(y, s, roc_auc_score),
                                                         pr_auc=average_precision_score(y, s), pr_auc_ci=boot_ci(y, s, average_precision_score))
s = test["transaction_amount"].values
results["Amount only (baseline)"] = dict(roc_auc=roc_auc_score(y, s), pr_auc=average_precision_score(y, s))
results["_data"] = dict(n_train_legit=int(len(legit)), n_test=int(len(test)), test_fraud_rate=float(y.mean()), features=FEATS)

json.dump(results, open(os.path.join(a.out, "ieee_cis_results.json"), "w"), indent=2)
rows = []
for k, v in results.items():
    if k.startswith("_"): continue
    r = dict(model=k, roc_auc=round(v["roc_auc"], 3), pr_auc=round(v["pr_auc"], 3))
    for op in ("at_A_gt_0_5", "at_A_gt_0_9"):
        if op in v:
            for mk, mv in v[op].items(): r[f"{op}_{mk}"] = round(mv, 3)
    rows.append(r)
tab = pd.DataFrame(rows); tab.to_csv(os.path.join(a.out, "ieee_cis_table.csv"), index=False)
pd.set_option("display.width", 220); print(tab.to_string(index=False)); print(json.dumps(results["_data"], indent=2))
