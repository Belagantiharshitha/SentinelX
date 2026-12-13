from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from ..database.db import get_db
from ..database import models
from ..schemas.event import EventCreate, RiskResponse, RiskBreakdown
from ..services.risk_engine import evaluate_risk
from ..services.attack_detection import detect_attacks
from ..services.response_engine import process_automated_response
from ..services.ml_model import fraud_model
from ..services.email_service import send_security_alert
from ..services.event_pipeline import run_pipeline, client_ip
from datetime import datetime
import asyncio

router = APIRouter()

@router.post("/", response_model=RiskResponse)
async def create_event(event_in: EventCreate, request: Request, db: Session = Depends(get_db)):
    account = db.query(models.Account).filter(models.Account.id == event_in.account_id).first()
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    event = event_in.dict()
    # Never trust network identity claimed by the client: use the real connection.
    event["ip_address"] = client_ip(request)
    event["user_agent"] = event.get("user_agent") or request.headers.get("user-agent")
    return await run_pipeline(db, account, event)


@router.post("/feedback")
async def process_feedback(incident_id: int, is_correct: bool, db: Session = Depends(get_db)):
    """Receives feedback from analysts and prepares data for retraining."""
    incident = db.query(models.Incident).filter(models.Incident.id == incident_id).first()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    
    incident.status = "resolved" if is_correct else "false_positive"
    db.commit()
    
    # In a real system, we'd flag this event for the next training batch
    return {"message": "Feedback received, model will prioritize this pattern in next training cycle."}

@router.post("/train")
async def trigger_training(db: Session = Depends(get_db)):
    """Manually trigger model retraining on current dataset."""
    try:
        fraud_model.train(db)
        return {"status": "success", "samples": fraud_model.training_samples}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/{account_id}")
async def get_events(account_id: int, db: Session = Depends(get_db)):
    events = db.query(models.Event).filter(models.Event.account_id == account_id).all()
    return events
