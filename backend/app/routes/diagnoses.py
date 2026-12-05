"""Diagnosis routes (Phase 2): diagnose an incident and read diagnoses back.

Phase 1 routes are untouched. Diagnosing never modifies the stored log,
never generates code fixes, and transitions the incident status from
``detected`` to ``diagnosed`` once a diagnosis has been persisted.
"""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.agents.diagnoser import DiagnoserAgent
from app.database import get_db
from app.models.diagnosis import Diagnosis
from app.models.incident import Incident
from app.schemas.diagnosis import DiagnosisResponse, EvidenceItem, SourceLocation
from app.services.event_bus import event_bus

router = APIRouter(prefix="/api/v1/incidents", tags=["diagnoses"])


def _to_response(row: Diagnosis) -> DiagnosisResponse:
    try:
        evidence = [EvidenceItem(**item) for item in json.loads(row.evidence_json or "[]")]
    except (json.JSONDecodeError, TypeError, ValueError):
        evidence = []
    try:
        missing = json.loads(row.missing_context_json or "[]")
        checks = json.loads(row.suggested_checks_json or "[]")
    except (json.JSONDecodeError, TypeError, ValueError):
        missing, checks = [], []
    primary = None
    if row.affected_file:
        primary = SourceLocation(file=row.affected_file, line=row.affected_line)
    return DiagnosisResponse(
        id=row.id,
        incident_id=row.incident_id,
        error_type=row.error_type,
        category=row.category,
        root_cause=row.root_cause,
        explanation=row.explanation,
        confidence=row.confidence,
        severity=row.severity,
        status=row.status,  # type: ignore[arg-type]
        primary_location=primary,
        evidence=evidence,
        missing_context=list(missing),
        suggested_checks=list(checks),
        provider=row.provider,
        created_at=row.created_at,
    )


def _get_incident_or_404(db: Session, incident_id: str) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident '{incident_id}' not found.",
        )
    return incident


@router.post(
    "/{incident_id}/diagnose",
    response_model=DiagnosisResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Diagnose an incident (root cause + confidence, no code fix)",
)
def diagnose_incident(incident_id: str, db: Session = Depends(get_db)) -> DiagnosisResponse:
    """Run the Diagnoser Agent over the incident's log and referenced source.

    Persists the diagnosis and returns it. Safe for missing source/log
    files: gaps are reported in ``missing_context`` instead of failing.
    """
    incident = _get_incident_or_404(db, incident_id)

    try:
        result = DiagnoserAgent().diagnose(incident)
    except ValueError as exc:  # e.g. misconfigured provider name
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    row = Diagnosis(
        id=str(uuid.uuid4()),
        incident_id=incident.id,
        provider=result.provider,
        status=result.status,
        category=result.category,
        root_cause=result.root_cause,
        explanation=result.explanation,
        confidence=result.confidence,
        severity=result.severity,
        error_type=result.error_type,
        affected_file=result.primary_location.file if result.primary_location else None,
        affected_line=result.primary_location.line if result.primary_location else None,
        evidence_json=json.dumps([item.model_dump() for item in result.evidence]),
        missing_context_json=json.dumps(result.missing_context),
        suggested_checks_json=json.dumps(result.suggested_checks),
    )
    db.add(row)
    previous_status = incident.status
    if incident.status == "detected":
        incident.status = "diagnosed"
    db.commit()
    db.refresh(row)
    event_bus.broadcast_sync(
        "diagnosis.completed",
        {"incident_id": incident.id, "diagnosis_id": row.id,
         "category": row.category, "error_type": row.error_type,
         "confidence": row.confidence, "status": row.status},
    )
    if incident.status != previous_status:
        event_bus.broadcast_sync(
            "incident.status_changed",
            {"incident_id": incident.id, "status": incident.status,
             "previous_status": previous_status},
        )
    return _to_response(row)


@router.get(
    "/{incident_id}/diagnosis",
    response_model=DiagnosisResponse,
    summary="Get the most recent diagnosis for an incident",
)
def get_latest_diagnosis(incident_id: str, db: Session = Depends(get_db)) -> DiagnosisResponse:
    """Return the latest persisted diagnosis, or 404 when none exists."""
    _get_incident_or_404(db, incident_id)
    row = (
        db.query(Diagnosis)
        .filter(Diagnosis.incident_id == incident_id)
        .order_by(Diagnosis.created_at.desc())
        .first()
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident '{incident_id}' has not been diagnosed yet.",
        )
    return _to_response(row)
