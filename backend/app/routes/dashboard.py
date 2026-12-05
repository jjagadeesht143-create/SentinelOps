"""Dashboard aggregation routes (Phase 6C/6D).

Every number is computed from the real Phase 1-5 tables at request time;
nothing is fabricated or hardcoded. Log-derived strings are redacted.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.diagnosis import Diagnosis
from app.models.incident import Incident
from app.models.verification import Verification
from app.models.workflow import Workflow, WorkflowApproval
from app.schemas.monitoring import AnalyticsResponse, OverviewResponse
from app.services.log_monitor import log_monitor
from app.services.redaction import redact_text

router = APIRouter(prefix="/api/v1/dashboard", tags=["dashboard"])

_OPEN_STATUSES = {"detected", "diagnosed"}


def _incident_summary(row: Incident) -> dict:
    return {
        "id": row.id,
        "filename": row.filename,
        "error_type": row.error_type,
        "error_message": redact_text(row.error_message, max_length=300),
        "status": row.status,
        "severity": row.severity,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@router.get("/overview", response_model=OverviewResponse, summary="Dashboard overview metrics")
def dashboard_overview(db: Session = Depends(get_db)) -> OverviewResponse:
    incidents = db.query(Incident).all()
    verifications = db.query(Verification).all()
    workflows = (
        db.query(Workflow).order_by(Workflow.created_at.desc()).all()
    )
    recent_incidents = (
        db.query(Incident).order_by(Incident.created_at.desc()).limit(10).all()
    )
    return OverviewResponse(
        total_incidents=len(incidents),
        open_incidents=sum(1 for i in incidents if i.status in _OPEN_STATUSES),
        critical_high_incidents=sum(1 for i in incidents if i.severity == "high"),
        verified_fixes=sum(1 for v in verifications if v.status == "passed"),
        pending_approvals=sum(1 for w in workflows if w.status == "awaiting_approval"),
        total_workflows=len(workflows),
        monitoring_running=log_monitor.is_running,
        recent_incidents=[_incident_summary(i) for i in recent_incidents],
        recent_workflows=[
            {
                "id": w.id, "incident_id": w.incident_id, "status": w.status,
                "stage": w.stage,
                "created_at": w.created_at.isoformat() if w.created_at else None,
            }
            for w in workflows[:10]
        ],
    )


@router.get("/analytics", response_model=AnalyticsResponse, summary="Dashboard analytics")
def dashboard_analytics(db: Session = Depends(get_db)) -> AnalyticsResponse:
    incidents = db.query(Incident).all()
    diagnoses = db.query(Diagnosis).all()
    verifications = db.query(Verification).all()
    workflows = db.query(Workflow).all()
    approvals = db.query(WorkflowApproval).all()

    now = datetime.now(timezone.utc)
    by_day: list[dict] = []
    for days_ago in range(13, -1, -1):
        day = (now - timedelta(days=days_ago)).date()
        count = sum(
            1 for i in incidents
            if i.created_at and i.created_at.date() == day
        )
        by_day.append({"date": day.isoformat(), "count": count})

    return AnalyticsResponse(
        total_incidents=len(incidents),
        severity_distribution=dict(Counter(i.severity for i in incidents)),
        status_distribution=dict(Counter(i.status for i in incidents)),
        category_distribution=dict(Counter(d.category for d in diagnoses)),
        verification_stats=dict(Counter(v.status for v in verifications)),
        workflow_stats=dict(Counter(w.status for w in workflows)),
        incidents_by_day=by_day,
        approval_stats=dict(Counter(a.decision for a in approvals)),
    )
