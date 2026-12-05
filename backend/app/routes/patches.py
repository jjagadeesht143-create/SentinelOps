"""Patch proposal routes (Phase 3).

Proposals are for human review only: generating one never edits source
files, never applies a patch, and never marks anything verified. The
incident's Phase 1/2 state is unchanged by proposal generation.
"""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.agents.fixer import FixerAgent
from app.database import get_db
from app.models.diagnosis import Diagnosis
from app.models.incident import Incident
from app.models.patch import PatchProposal
from app.schemas.patch import PatchProposalResponse
from app.services.event_bus import event_bus

incidents_router = APIRouter(prefix="/api/v1/incidents", tags=["patches"])
patches_router = APIRouter(prefix="/api/v1/patches", tags=["patches"])


def _to_response(row: PatchProposal) -> PatchProposalResponse:
    try:
        tests = json.loads(row.suggested_tests_json or "[]")
    except (json.JSONDecodeError, TypeError, ValueError):
        tests = []
    return PatchProposalResponse(
        id=row.id,
        incident_id=row.incident_id,
        diagnosis_id=row.diagnosis_id,
        affected_file=row.affected_file,
        affected_line=row.affected_line,
        problem_description=row.problem_description,
        root_cause_explanation=row.root_cause_explanation,
        proposed_diff=row.proposed_diff,
        diff_available=row.diff_available,
        suggested_fix=row.suggested_fix,
        change_explanation=row.change_explanation,
        suggested_tests=list(tests),
        status=row.status,  # type: ignore[arg-type]
        application_status="not_applied",
        verification_status="not_verified",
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


def _latest_diagnosis(db: Session, incident_id: str) -> Diagnosis | None:
    return (
        db.query(Diagnosis)
        .filter(Diagnosis.incident_id == incident_id)
        .order_by(Diagnosis.created_at.desc())
        .first()
    )


def _latest_patch(db: Session, incident_id: str) -> PatchProposal | None:
    return (
        db.query(PatchProposal)
        .filter(PatchProposal.incident_id == incident_id)
        .order_by(PatchProposal.created_at.desc())
        .first()
    )


@incidents_router.post(
    "/{incident_id}/patches",
    response_model=PatchProposalResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a patch proposal for an incident (review only, never applied)",
)
def generate_patch_proposal(
    incident_id: str, db: Session = Depends(get_db)
) -> PatchProposalResponse:
    """Create a patch proposal from the incident's latest diagnosis.

    Requires an existing diagnosis: diagnose the incident first
    (``POST /{incident_id}/diagnose``). The proposal is persisted with
    status ``pending_review``; no source file is modified.
    """
    incident = _get_incident_or_404(db, incident_id)
    diagnosis = _latest_diagnosis(db, incident_id)
    if diagnosis is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Incident '{incident_id}' has no diagnosis yet. "
                "Diagnose it first via POST /api/v1/incidents/{incident_id}/diagnose "
                "before generating a patch proposal."
            ),
        )

    try:
        result = FixerAgent().propose(incident, diagnosis)
    except ValueError as exc:  # e.g. misconfigured provider name
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    row = PatchProposal(
        id=str(uuid.uuid4()),
        incident_id=incident.id,
        diagnosis_id=diagnosis.id,
        provider=result.provider,
        status=result.status,
        affected_file=result.affected_file,
        affected_line=result.affected_line,
        problem_description=result.problem_description,
        root_cause_explanation=result.root_cause_explanation,
        proposed_diff=result.proposed_diff,
        diff_available=result.diff_available,
        suggested_fix=result.suggested_fix,
        change_explanation=result.change_explanation,
        suggested_tests_json=json.dumps(result.suggested_tests),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    event_bus.broadcast_sync(
        "patch.proposed",
        {"incident_id": incident.id, "patch_id": row.id,
         "diagnosis_id": row.diagnosis_id, "status": row.status,
         "diff_available": row.diff_available},
    )
    return _to_response(row)


@incidents_router.get(
    "/{incident_id}/patch",
    response_model=PatchProposalResponse,
    summary="Get the most recent patch proposal for an incident",
)
def get_latest_patch_for_incident(
    incident_id: str, db: Session = Depends(get_db)
) -> PatchProposalResponse:
    """Return the latest proposal for the incident, or a clear 404."""
    _get_incident_or_404(db, incident_id)
    if _latest_diagnosis(db, incident_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident '{incident_id}' has not been diagnosed yet, so no patch proposal can exist.",
        )
    row = _latest_patch(db, incident_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident '{incident_id}' has no patch proposal yet. Generate one via POST /api/v1/incidents/{incident_id}/patches.",
        )
    return _to_response(row)


@patches_router.get(
    "/{patch_id}",
    response_model=PatchProposalResponse,
    summary="Retrieve one patch proposal by its patch ID",
)
def get_patch_by_id(patch_id: str, db: Session = Depends(get_db)) -> PatchProposalResponse:
    """Return a single patch proposal or 404 when it does not exist."""
    row = db.get(PatchProposal, patch_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Patch proposal '{patch_id}' not found.",
        )
    return _to_response(row)
