"""Live red-team campaign v2 against a running SentinelX server (realistic setup).

Real HTTP against http://127.0.0.1:8000 (live FastAPI app, SQLite DB, rule engine,
ML model, risk aggregation, response/lockout engine). One fresh account per scored
session, so sessions never interfere through the rules' time windows.

Phase A: create one account per scored session via the API.
Phase B: set each account's reputation from a credit-score draw (as the project's
         own seeding does) and insert backdated legitimate history (a login and a
         few transactions, days ago) directly in the DB, so time-window rules see
         realistic history. For impossible-travel the victim's prior login is placed
         now-delay (delay 5-240 min) to exercise both sides of the 30-min window.
Phase C: run each scored session live over real HTTP.
No HTTP is sent during phase B, so there is no write contention with the server.
Outputs ground_truth.csv for score.py.
"""
import csv, random, string, threading, time, sqlite3, math, datetime as dt
from concurrent.futures import ThreadPoolExecutor
import httpx

import os
BASE = os.environ.get("SENTINELX_URL", "http://127.0.0.1:8000")
DB = os.environ.get("SENTINELX_DB", "../Backend/live.db")
rng = random.Random(7)
VUA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
AUA = ["python-requests/2.31", "curl/8.4.0", "Hydra", "Go-http-client/1.1", "Mozilla/5.0 (X11; Linux x86_64)"]
DEVICES = ["iPhone 15", "Samsung S24", "MacBook Pro", "Windows PC", "iPad Air"]
CITIES = ["Hyderabad", "Mumbai", "Delhi", "Chennai", "Bengaluru", "Kolkata", "Pune", "Jaipur"]
PASS = "password123"
_n = 0; _lock = threading.Lock(); rows = []

def uid():
    global _n
    with _lock:
        _n += 1; return _n

def now():
    return dt.datetime.now(dt.UTC).replace(tzinfo=None)

def login(cli, a, password, ip, ua, dev, loc, fp):
    return cli.post(f"{BASE}/api/accounts/login", headers={"X-Forwarded-For": ip, "User-Agent": ua},
                    json={"email": a["email"], "password": password, "device": dev, "location": loc, "fingerprint": fp}, timeout=30)

def event(cli, a, etype, ip, ua, dev, loc, fp, amount=None):
    b = {"account_id": a["id"], "event_type": etype, "ip_address": ip, "device": dev, "location": loc,
         "user_agent": ua, "browser_fingerprint": fp}
    if amount is not None:
        b["transaction_amount"] = amount
    return cli.post(f"{BASE}/api/events/", headers={"X-Forwarded-For": ip, "User-Agent": ua}, json=b, timeout=30)

def record(a, kind, scenario, t0, params):
    with _lock:
        rows.append(dict(account_id=a["id"], email=a["email"], kind=kind, scenario=scenario,
                         start=t0.isoformat(), end=now().isoformat(), params=str(params)))

# ---- scenarios: operate on an already-created, pre-seeded account `a` ----
def benign_normal(cli, a):
    t0 = now(); login(cli, a, PASS, a["ip"], a["ua"], a["dev"], a["loc"], a["fp"])
    for _ in range(rng.randint(1, 3)):
        event(cli, a, "transaction", a["ip"], a["ua"], a["dev"], a["loc"], a["fp"], amount=round(rng.uniform(20, 800), 2))
    record(a, "benign", "benign_normal", t0, {})

def benign_typo(cli, a):
    t0 = now(); n = rng.randint(1, 4)
    for _ in range(n):
        login(cli, a, "wrongpass", a["ip"], a["ua"], a["dev"], a["loc"], a["fp"]); time.sleep(rng.uniform(0.1, 0.4))
    login(cli, a, PASS, a["ip"], a["ua"], a["dev"], a["loc"], a["fp"])
    event(cli, a, "transaction", a["ip"], a["ua"], a["dev"], a["loc"], a["fp"], amount=round(rng.uniform(20, 800), 2))
    record(a, "benign", "benign_typo", t0, {"failures": n})

def benign_new_device(cli, a):
    t0 = now(); nd = rng.choice([d for d in DEVICES if d != a["dev"]]); nf = f"fp-newdev-{a['id']}"
    nua = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
    login(cli, a, PASS, a["ip"], nua, nd, a["loc"], nf)
    event(cli, a, "transaction", a["ip"], nua, nd, a["loc"], nf, amount=round(rng.uniform(20, 800), 2))
    record(a, "benign", "benign_new_device", t0, {})

def benign_travel(cli, a):
    t0 = now(); loc = rng.choice([c for c in CITIES if c != a["loc"]]); ip = f"172.16.{rng.randint(1,250)}.9"
    login(cli, a, PASS, ip, a["ua"], a["dev"], loc, a["fp"])
    event(cli, a, "transaction", ip, a["ua"], a["dev"], loc, a["fp"], amount=round(rng.uniform(20, 800), 2))
    record(a, "benign", "benign_travel", t0, {"to": loc})

def brute_force(cli, a):
    t0 = now(); n = rng.randint(3, 15); ip = f"91.{rng.randint(1,250)}.0.7"; ua = rng.choice(AUA)
    for _ in range(n):
        login(cli, a, "x" + str(rng.randint(0, 9999)), ip, ua, "bot", a["loc"], "none"); time.sleep(rng.uniform(0.05, 0.25))
    record(a, "attack", "brute_force", t0, {"failures": n})

def credential_stuffing(cli, a):
    t0 = now(); n = rng.randint(1, 8); ua = rng.choice(AUA)
    for k in range(n):
        login(cli, a, "leaked" + str(k), f"45.{rng.randint(1,250)}.{k}.{rng.randint(1,250)}", ua, "bot", a["loc"], "none"); time.sleep(rng.uniform(0.1, 0.5))
    cracked = rng.random() < 0.3
    if cracked:
        login(cli, a, PASS, "45.9.9.9", ua, "bot", a["loc"], "none")
    record(a, "attack", "credential_stuffing", t0, {"failures": n, "cracked": cracked})

def account_takeover(cli, a):
    t0 = now(); u = rng.random(); n = 0 if u < 0.4 else (rng.randint(1, 2) if u < 0.7 else rng.randint(3, 6))
    ip = f"185.{rng.randint(1,250)}.3.3"; spoof = rng.random() < 0.3
    ua = a["ua"] if spoof else rng.choice(AUA); dev = "unknown-device"; fp = a["fp"] if spoof else "fp-attacker"
    for _ in range(n):
        login(cli, a, "guess", ip, ua, dev, a["loc"], fp); time.sleep(rng.uniform(0.1, 0.3))
    login(cli, a, PASS, ip, ua, dev, a["loc"], fp)
    amt = round(min(8000, max(200, rng.lognormvariate(7.3, 0.7))), 2)
    event(cli, a, "transaction", ip, ua, dev, a["loc"], fp, amount=amt)
    record(a, "attack", "account_takeover", t0, {"failures": n, "spoofed_ua": spoof, "amount": amt})

def impossible_travel(cli, a):
    t0 = now(); loc = rng.choice([c for c in CITIES if c != a["loc"]])
    login(cli, a, PASS, "203.0.113.5", a["ua"], a["dev"], loc, a["fp"])
    record(a, "attack", "impossible_travel", t0, {"delay_min": round(a["first_login_delay_min"])})

def session_hijacking(cli, a):
    t0 = now(); spoof = rng.random() < 0.4
    ua = a["ua"] if spoof else rng.choice(AUA); fp = a["fp"] if spoof else "fp-stolen"
    event(cli, a, "transaction", "198.51.100.7", ua, a["dev"], a["loc"], fp, amount=round(rng.uniform(50, 900), 2))
    record(a, "attack", "session_hijacking", t0, {"spoofed_ua": spoof})

def high_value_transfer(cli, a):
    t0 = now(); amt = round(math.exp(rng.uniform(math.log(1500), math.log(25000))), 2)
    event(cli, a, "transaction", a["ip"], a["ua"], a["dev"], a["loc"], a["fp"], amount=amt)
    record(a, "attack", "high_value_transfer", t0, {"amount": amt})

def low_and_slow(cli, a):
    t0 = now(); k = rng.randint(2, 6)
    for _ in range(k):
        event(cli, a, "transaction", a["ip"], a["ua"], a["dev"], a["loc"], a["fp"], amount=round(max(300, a["avg"] * rng.uniform(1.5, 5)), 2)); time.sleep(rng.uniform(0.1, 0.3))
    record(a, "attack", "low_and_slow", t0, {"transfers": k})

def status_tampering(cli, a):
    t0 = now(); event(cli, a, "status_change", "internal-admin", "Core-Server", a["dev"], a["loc"], a["fp"])
    record(a, "attack", "status_tampering", t0, {})

PLAN = ([benign_normal] * 120 + [benign_typo] * 60 + [benign_new_device] * 60 + [benign_travel] * 60 +
        [brute_force] * 40 + [credential_stuffing] * 40 + [account_takeover] * 40 + [impossible_travel] * 40 +
        [session_hijacking] * 40 + [high_value_transfer] * 40 + [low_and_slow] * 40 + [status_tampering] * 40)
rng.shuffle(PLAN)

# ---------- Phase A: create accounts ----------
def mk_account(cli, fn):
    i = uid(); dev = rng.choice(DEVICES); loc = rng.choice(CITIES)
    email = f"rt2_{i}_{''.join(rng.choice(string.ascii_lowercase) for _ in range(4))}@probe.local"
    cs = rng.randint(520, 800); rep = max(0, min(300, ((850 - cs) / 10) * 3))
    r = cli.post(f"{BASE}/api/accounts/", json={"account_number": f"ACC-R2-{i}", "holder_name": f"User {i}", "email": email,
        "password": PASS, "baseline_avg_transaction": round(rng.uniform(80, 600), 2), "baseline_primary_device": dev,
        "baseline_primary_location": loc, "baseline_login_start_hour": 0, "baseline_login_end_hour": 23}, timeout=30)
    r.raise_for_status(); aid = r.json()["id"]
    return dict(id=aid, email=email, dev=dev, loc=loc, ua=VUA, fp=f"fp-{aid}", ip=f"10.0.{aid%250}.5",
                avg=rng.uniform(80, 600), rep=rep, fn=fn.__name__,
                first_login_delay_min=(rng.uniform(5, 240) if fn.__name__ == "impossible_travel" else None))

with httpx.Client() as cli:
    prepared = [(fn, mk_account(cli, fn)) for fn in PLAN]
print(f"Phase A: created {len(prepared)} accounts")

# ---------- Phase B: realistic reputation + backdated history ----------
con = sqlite3.connect(DB, timeout=60); con.execute("PRAGMA busy_timeout=60000")
cols = [r[1] for r in con.execute("PRAGMA table_info(events)")]
def hist_event(aid, etype, ts, dev, loc, ua, fp, amount, risk):
    d = {"account_id": aid, "event_type": etype, "ip_address": f"10.0.{aid%250}.5", "device": dev, "location": loc,
         "user_agent": ua, "browser_fingerprint": fp, "transaction_amount": amount, "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S.%f"),
         "risk_contribution": risk, "detected_attack_type": "", "ml_fraud_score": 0.0, "ml_explanation": "", "ml_pca_x": 0.0, "ml_pca_y": 0.0}
    keys = [k for k in d if k in cols]
    con.execute(f"INSERT INTO events ({','.join(keys)}) VALUES ({','.join('?'*len(keys))})", [d[k] for k in keys])
for fn, a in prepared:
    con.execute("UPDATE accounts SET reputation_score=?, risk_score=? WHERE id=?", (a["rep"], a["rep"], a["id"]))
    base = now()
    if a["fn"] == "impossible_travel":
        hist_event(a["id"], "login_success", base - dt.timedelta(minutes=a["first_login_delay_min"]), a["dev"], a["loc"], a["ua"], a["fp"], None, a["rep"])
    else:
        hist_event(a["id"], "login_success", base - dt.timedelta(days=rng.uniform(2, 6)), a["dev"], a["loc"], a["ua"], a["fp"], None, a["rep"])
        for _ in range(3):
            hist_event(a["id"], "transaction", base - dt.timedelta(days=rng.uniform(0.5, 5)), a["dev"], a["loc"], a["ua"], a["fp"], round(rng.uniform(20, a["avg"] * 2), 2), a["rep"])
con.commit(); con.close()
print("Phase B: seeded reputation + backdated history")

# ---------- Phase C: run live sessions ----------
def run_one(item):
    fn, a = item
    with httpx.Client() as cli:
        for attempt in range(3):
            try:
                fn(cli, a); return
            except Exception as e:
                if attempt == 2:
                    with _lock:
                        rows.append(dict(account_id=-1, email="", kind="error", scenario=fn.__name__, start=now().isoformat(), end=now().isoformat(), params=str(e)[:120]))
                time.sleep(0.5)
t0 = time.time()
with ThreadPoolExecutor(max_workers=12) as ex:
    list(ex.map(run_one, prepared))
elapsed = time.time() - t0
with open(os.environ.get("GT_OUT", "live_ground_truth.csv"), "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=["account_id", "email", "kind", "scenario", "start", "end", "params"]); w.writeheader(); w.writerows(rows)
errs = [r for r in rows if r["kind"] == "error"]
print(f"Phase C: sessions={len([r for r in rows if r['kind']!='error'])} errors={len(errs)} elapsed={elapsed:.0f}s")
if errs:
    print("sample error:", errs[0]["scenario"], errs[0]["params"])
