# SentinelX live evaluation kit

Tools to measure SentinelX on real attacks and real users, instead of only the
offline simulation. The server-side event capture these tools rely on is already
merged into this branch (and into `main`); `server-side-capture.patch` is kept only
for applying the same change to another branch or fork.

## Contents

| File | Purpose |
|---|---|
| `LIVE_TEST_GUIDE.md` | Step-by-step guide: deploy, run real users for a few days, then a red-team, then score. Read this first. |
| `live_campaign.py` | Automated real-HTTP campaign against a running server (randomised attacks + benign traffic, one fresh account per session). What we used for the paper's live results. |
| `live_score.py` | Scores `live_campaign.py` runs from the server database → per-class detection, false-positive and enforcement rates with 95% confidence intervals. |
| `score_live.py` | Scores a **human** red-team exercise from the server database plus a ground-truth sheet. |
| `ground_truth_template.csv` | Template sheet for a human red-team: one row per session. |
| `ieee_cis_eval.py` | Evaluates the Isolation Forest on the real IEEE-CIS Fraud Detection dataset (download from Kaggle). |
| `server-side-capture.patch` | The server-side event-capture change, for other branches/forks. |

## Quick start (automated live campaign)

```bash
# 1. start the server on a fresh database
cd Backend
DATABASE_URL="sqlite:///./live.db" python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 2. in another shell, edit the DB path at the top of live_campaign.py / live_score.py
#    to point at Backend/live.db, then:
SENTINELX_DB=Backend/live.db GT_OUT=live-kit/gt.csv python -I live-kit/live_campaign.py
SENTINELX_DB=Backend/live.db GT_OUT=live-kit/gt.csv python -I live-kit/live_score.py
```

Requires: `httpx`, plus the backend's own dependencies.

## Human red-team + real users

See `LIVE_TEST_GUIDE.md`. In short: deploy the server, have real people use it
normally for several days, then have attackers hit it with real tools, logging each
session in `ground_truth_template.csv`. Then:

```bash
python -I live-kit/score_live.py Backend/<your-db>.db ground_truth.csv results/
```

Get consent from participants and clear any approval your institution requires before
running a study with real users.

## Public fraud dataset

Download `train_transaction.csv` and `train_identity.csv` from Kaggle's
*IEEE-CIS Fraud Detection* competition (free account), then:

```bash
python -I live-kit/ieee_cis_eval.py <dir-with-csvs> results_ieee/
```
