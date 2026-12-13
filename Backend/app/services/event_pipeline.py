"""Server-side SentinelX event pipeline.

Shared by /api/events and the authentication routes so that security events are
recorded on the server, with the real client IP and User-Agent, instead of being
reported (or not reported) by the browser.
"""
import asyncio
from datetime import datetime

from fastapi import Request
from sqlalchemy.orm import Session

from ..database import models
from .attack_detection import detect_attacks
from .email_service import send_security_alert
from .ml_model import fraud_model
from .response_engine import process_automated_response
from .risk_engine import evaluate_risk


def client_ip(request: Request) -> str:
    """Real client address; honours X-Forwarded-For when the API sits behind a proxy."""
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


async def run_pipeline(db: Session, account: models.Account, event: dict) -> dict:
    """Score one event with rules + ML + baseline, store it, and apply the automated response."""
    event["account_id"] = account.id
    event.setdefault("timestamp", datetime.utcnow())

    if event.get("event_type") == "login_success":
        dev = event.get("device")
        if dev and dev != account.baseline_primary_device:
            asyncio.create_task(send_security_alert(
                user_email=account.email, user_name=account.holder_name, device=dev,
                location=event.get("location") or "Unknown", timestamp=datetime.utcnow()))

    attack_results = detect_attacks(db, account.id, event)
    ml_prediction = fraud_model.predict(event, db=db, account=account)
    ml_fraud_score = ml_prediction["fraud_probability"]
    risk_results = evaluate_risk(account, event, attack_results["attack_contribution"], ml_fraud_score)

    columns = {c.name for c in models.Event.__table__.columns}
    stored = {k: v for k, v in event.items() if k in columns}
    db.add(models.Event(
        **stored,
        risk_contribution=risk_results["new_risk_score"],
        detected_attack_type=", ".join(attack_results["detected_attacks"]),
        ml_fraud_score=ml_fraud_score,
        ml_explanation=", ".join(ml_prediction.get("explanation", [])),
        ml_pca_x=ml_prediction.get("pca", [0, 0])[0],
        ml_pca_y=ml_prediction.get("pca", [0, 0])[1]))

    account.risk_score = risk_results["new_risk_score"]
    account.risk_level = risk_results["risk_level"]
    action_taken = await process_automated_response(
        db, account, risk_results, attack_results, ml_prediction.get("explanation", []))
    db.commit()
    db.refresh(account)

    return {
        "new_risk_score": risk_results["new_risk_score"],
        "risk_level": risk_results["risk_level"],
        "account_status": account.account_status,
        "detected_attacks": attack_results["detected_attacks"],
        "action_taken": action_taken,
        "ml_fraud_score": ml_fraud_score,
        "ml_is_anomaly": ml_prediction["is_anomaly"],
        "risk_breakdown": {
            "baseline_deviation": risk_results["baseline_deviation"],
            "attack_contribution": risk_results["attack_contribution"],
            "ml_fraud_score": ml_fraud_score,
            "ml_contribution": risk_results.get("ml_contribution", 0.0),
        },
    }
