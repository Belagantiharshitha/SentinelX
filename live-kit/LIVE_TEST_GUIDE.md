# SentinelX live evaluation: red-team + real users

Goal: measure SentinelX on real attacks and real users, so the paper reports measured numbers instead of simulated ones.
Plan for about 7–10 days: 3–5 days of normal use to build baselines, then 2–3 days of attacks while normal use continues.

## 0. Rules before you start

- Attack **only your own SentinelX server**. Never point any tool at another system, the university network, or a real bank.
- Every participant uses a **new password made only for this test**, never one they use anywhere else.
- Benign users are human participants. Give each one a short consent note: what is recorded (IP address, device, browser, login times, test transfers), that it is used only for this paper, and that data is deleted afterwards. Ask your guide whether the department needs its own approval. Update the paper's *Ethics* and *Consent* declarations to match.
- Nothing in the bank is real money; transfers are simulated.

## 1. Fix the code first (required)

In the released code the bank web page reports events to SentinelX, and `/api/accounts/login` records nothing. A script that calls the login API directly is never seen: we confirmed 7 wrong passwords from one IP produced **zero events and no incidents**. Apply the patch:

```bash
cd SentinelX
git checkout -b live-evaluation
git am < 0001-Server-side-security-events-for-live-evaluation.patch
```

The patch makes the server record every login attempt with the real client IP and User-Agent, refuses logins to locked accounts, and stops trusting the IP the browser claims.

Then, by hand: **revoke the OpenAI key on the OpenAI website**, delete it from `Backend/app/config.py` (leave `OPENAI_API_KEY: str = ""`), and put the new key in a `.env` file that is not committed. Remove the old key from git history (for example with `git filter-repo` or BFG).

## 2. Deploy

- One VM or cloud server (2 vCPU, 4 GB is enough). Run the backend with `uvicorn app.main:app --host 0.0.0.0 --port 8000` and serve the built Novus Bank and SOC dashboard.
- Change the front-end URLs from `http://localhost:8000` to the server's address.
- If you use nginx in front, pass `X-Forwarded-For` so SentinelX sees real client IPs.
- Start from an empty database (`sentinelx_v4.db`). Keep the server clock on UTC; the score script converts the IST times on the sheet.
- Back up the database file every day.

## 3. Accounts and normal use (benign traffic)

- 15–25 benign participants, each with their own account, plus 8–10 **victim accounts** whose owners also use them normally.
- During days 1–5 everyone logs in from their usual phone/laptop and makes 1–3 small transfers a day, at times that suit them.
- Encourage real-life variety and log it: logging in from a friend's laptop or a new phone, from home and from college, mistyping the password, logging in while travelling. These are what produce false alarms, and the paper needs to measure them.
- Each benign session goes in the sheet with `kind=benign` (one row per login session). A Google Form that writes to a sheet makes this easy.

## 4. Attacks (days 6–8)

Give attackers a scenario and a target, not exact thresholds; let them choose their own speed, number of attempts and tooling, the way a real attacker would. Ask at least some of them to try to **stay under the radar** (slow down, use a normal browser user-agent, use a VPN in the victim's city).

Aim for **at least 20 sessions per scenario** (more is better; 20 gives roughly ±15–20% margins).

| Scenario | What the attacker does | Typical tools |
|---|---|---|
| `brute_force` | Many password guesses on one victim from one IP | Hydra, Burp Intruder, a Python script |
| `credential_stuffing` | Try a small list of leaked-style email/password pairs across several accounts, rotating IPs or pacing slowly | Python script, proxy rotation or several machines |
| `account_takeover` | Victim's real password is handed to the attacker (simulating phishing); attacker logs in from their own device and makes a transfer | normal browser |
| `impossible_travel` | Victim logs in normally; minutes later attacker logs in with the same credentials via a VPN in another city/country | browser + VPN |
| `session_hijacking` | Copy the victim's session token/cookie from their browser (with permission) and use it from another browser or machine | browser dev tools, curl |
| `high_value_transfer` | After logging in, transfer a large amount (pick any value) | browser |
| `low_and_slow` | Several moderate transfers spread over hours, from the victim's usual device | browser |
| `status_tampering` | Insider changes an account's status through the admin/internal API | API call |

Never run an attack on an account while its owner is in a benign session; leave at least 30 minutes between sessions on the same account.

## 5. The logging sheet

Use `ground_truth_template.csv`. One row per session, **filled in at the time**, not from memory:

`run_id, kind, scenario, actor, target_email, start_ist, end_ist, source_ip, tool, notes`

- `start_ist` / `end_ist` as `2027-01-20 14:05:00` (Indian time, to the minute or better).
- `notes`: anything unusual ("used VPN to Mumbai", "copied victim's user-agent", "typed password wrong twice").

## 6. Score it

```bash
python -I score_live.py sentinelx_v4.db ground_truth.csv results/
```

This produces per-scenario detection rates with 95% confidence intervals, enforcement rates, median time-to-detect, overall precision/recall/false-positive rate, and flags sessions that produced no events (usually a time-zone mistake on the sheet or the patch not being deployed).

Also export from the SOC dashboard: screenshots of incidents during the attack days (full screen, at least 1,920 px wide) for the paper's figures.

## 7. Public dataset (machine-learning layer)

Download `train_transaction.csv` and `train_identity.csv` from Kaggle's *IEEE-CIS Fraud Detection* competition (free account; accept the competition rules), then:

```bash
python -I ieee_cis_eval.py ieee-cis/ results_ieee/
```

This tests the Isolation Forest on about 590,000 real card-not-present transactions with fraud labels, with a time-based train/test split. It compares against Local Outlier Factor and an amount-only baseline and reports ROC-AUC, PR-AUC and precision/recall at SentinelX's operating points. Send the `results_ieee/` folder (or the CSVs) back for the paper.

## 8. What to send back for the paper

- `results/` from step 6 and `results_ieee/` from step 7
- the filled ground-truth sheet (anonymise names to `A1`, `U3`, ...)
- the database file (kept private, not published) in case numbers need re-checking
- 3–4 full-resolution dashboard screenshots
