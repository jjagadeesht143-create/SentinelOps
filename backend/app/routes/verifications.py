"""Verification routes (Phase 4).

Starting a verification never modifies original project files and never
applies the patch outside the isolated workspace. Reports are persisted
for every terminal outcome — passed, failed, and inconclusive alike.
"""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.agents.verifier import VerifierAgent
from app.database import get_db
from app.models.incident import Incident
from app.models.patch import PatchProposal
from app.models.verification import Verification
from app.schemas.verification import CommandResult, VerificationResponse
from app.services.event_bus import event_bus

patches_router = APIRouter(prefix="/api/v1/patches", tags=["verifications"])
verifications_router = APIRouter(prefix="/api/v1/verifications", tags=["verifications"])


def _to_response(row: Verification) -> VerificationResponse:
    try:
        commands = [CommandResult(**c) for c in json.loads(row.commands_json or "[]")]
    except (json.JSONDecodeError, TypeError, ValueError):
        commands = []
    try:
        notes = json.loads(row.notes_json or "[]")
    except (json.JSONDecodeError, TypeError, ValueError):
        notes = []
    return VerificationResponse(
        id=row.id,
        patch_id=row.patch_id,
        incident_id=row.incident_id,
        status=row.status,  # type: ignore[arg-type]
        stage=row.stage,
        isolation_backend=row.isolation_backend,
        isolation_level=row.isolation_level,
        patch_applied=row.patch_applied,
        summary=row.summary,
        error=row.error,
        notes=list(notes),
        commands=commands,
        duration_ms=row.duration_ms,
        created_at=row.created_at,
    )


def _get_patch_or_404(db: Session, patch_id: str) -> PatchProposal:
    patch = db.get(PatchProposal, patch_id)
    if patch is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Patch proposal '{patch_id}' not found.",
        )
    return patch


@patches_router.post(
    "/{patch_id}/verify",
    response_model=VerificationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Verify a patch proposal in an isolated workspace (originals untouched)",
)
def verify_patch(patch_id: str, db: Session = Depends(get_db)) -> VerificationResponse:
    """Run isolated verification for the patch and persist the report.

    Outcome is one of passed / failed / inconclusive. When safe isolation
    is unavailable the report is ``inconclusive`` and nothing executes.
    """
    patch = _get_patch_or_404(db, patch_id)
    incident = db.get(Incident, patch.incident_id)
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident '{patch.incident_id}' for patch '{patch_id}' not found.",
        )

    row = Verification(
        id=str(uuid.uuid4()),
        patch_id=patch.id,
        incident_id=patch.incident_id,
        status="running",
        stage="validation",
    )
    db.add(row)
    db.commit()
    db.refresh(row)

    result = VerifierAgent().verify(patch, incident)

    row.status = result.status
    row.stage = result.stage
    row.isolation_backend = result.isolation_backend
    row.isolation_level = result.isolation_level
    row.patch_applied = result.patch_applied
    row.summary = result.summary
    row.error = result.error
    row.notes_json = json.dumps(result.notes)
    row.commands_json = json.dumps([c.model_dump() for c in result.commands])
    row.duration_ms = result.duration_ms
    db.commit()
    db.refresh(row)
    event_bus.broadcast_sync(
        "verification.completed",
        {"verification_id": row.id, "patch_id": row.patch_id,
         "incident_id": row.incident_id, "status": row.status,
         "stage": row.stage},
    )
    return _to_response(row)


@patches_router.get(
    "/{patch_id}/verification",
    response_model=VerificationResponse,
    summary="Get the most recent verification report for a patch",
)
def get_latest_verification(patch_id: str, db: Session = Depends(get_db)) -> VerificationResponse:
    """Return the latest verification report, or a clear 404."""
    _get_patch_or_404(db, patch_id)
    row = (
        db.query(Verification)
        .filter(Verification.patch_id == patch_id)
        .order_by(Verification.created_at.desc())
        .first()
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Patch proposal '{patch_id}' has not been verified yet.",
        )
    return _to_response(row)


@verifications_router.get(
    "/{verification_id}",
    response_model=VerificationResponse,
    summary="Retrieve one verification report by its ID",
)
def get_verification_by_id(
    verification_id: str, db: Session = Depends(get_db)
) -> VerificationResponse:
    """Return a single verification report or 404 when it does not exist."""
    row = db.get(Verification, verification_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Verification report '{verification_id}' not found.",
        )
    return _to_response(row)
