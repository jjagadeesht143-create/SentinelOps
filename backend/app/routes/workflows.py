"""Workflow routes (Phase 5 — Supervisor Agent).

Starting a workflow runs Diagnoser -> Fixer -> Verifier synchronously and
stops at ``awaiting_approval`` (verification passed), ``verification_failed``
(verification failed/inconclusive), or ``failed`` (agent failure). Human
approval/rejection only records a decision: it never applies a patch,
modifies sources, or deploys anything.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.agents.supervisor import (
    DuplicateActiveWorkflowError,
    SupervisorAgent,
    WorkflowStateError,
)
from app.database import get_db
from app.models.diagnosis import Diagnosis
from app.models.incident import Incident
from app.models.patch import PatchProposal
from app.models.verification import Verification
from app.models.workflow import (
    Workflow,
    WorkflowApproval,
    WorkflowExecution,
    WorkflowTransition,
)
from app.routes.diagnoses import _to_response as _diagnosis_response
from app.routes.patches import _to_response as _patch_response
from app.routes.verifications import _to_response as _verification_response
from app.services.event_bus import event_bus
from app.schemas.incident import IncidentResponse
from app.schemas.workflow import (
    AgentExecutionResponse,
    ApprovalRequest,
    ApprovalResponse,
    WorkflowDetailResponse,
    WorkflowHistoryResponse,
    WorkflowReportResponse,
    WorkflowResponse,
    WorkflowStatus,
    WorkflowTransitionResponse,
)

incidents_router = APIRouter(prefix="/api/v1/incidents", tags=["workflows"])
workflows_router = APIRouter(prefix="/api/v1/workflows", tags=["workflows"])


def get_supervisor_agent() -> SupervisorAgent:
    """Factory (patched in tests to inject failing agents)."""
    return SupervisorAgent()


def _executions(db: Session, workflow_id: str) -> list[WorkflowExecution]:
    return (
        db.query(WorkflowExecution)
        .filter(WorkflowExecution.workflow_id == workflow_id)
        .order_by(WorkflowExecution.started_at.asc())
        .all()
    )


def _transitions(db: Session, workflow_id: str) -> list[WorkflowTransition]:
    return (
        db.query(WorkflowTransition)
        .filter(WorkflowTransition.workflow_id == workflow_id)
        .order_by(WorkflowTransition.created_at.asc())
        .all()
    )


def _approval(db: Session, workflow_id: str) -> WorkflowApproval | None:
    return (
        db.query(WorkflowApproval)
        .filter(WorkflowApproval.workflow_id == workflow_id)
        .first()
    )


def _execution_response(row: WorkflowExecution) -> AgentExecutionResponse:
    return AgentExecutionResponse(
        id=row.id, workflow_id=row.workflow_id, agent_name=row.agent_name,
        stage=row.stage, status=row.status, attempt=row.attempt,
        result_id=row.result_id, error=row.error, started_at=row.started_at,
        completed_at=row.completed_at, duration_ms=row.duration_ms,
    )


def _transition_response(row: WorkflowTransition) -> WorkflowTransitionResponse:
    return WorkflowTransitionResponse(
        id=row.id, workflow_id=row.workflow_id, from_status=row.from_status,
        to_status=row.to_status, stage=row.stage, actor=row.actor,
        detail=row.detail, created_at=row.created_at,
    )


def _approval_response(row: WorkflowApproval) -> ApprovalResponse:
    return ApprovalResponse(
        id=row.id, workflow_id=row.workflow_id, patch_id=row.patch_id,
        verification_id=row.verification_id, decision=row.decision,
        reviewer=row.reviewer, comment=row.comment, created_at=row.created_at,
    )


def _detail(db: Session, workflow: Workflow) -> WorkflowDetailResponse:
    approval = _approval(db, workflow.id)
    return WorkflowDetailResponse(
        id=workflow.id, incident_id=workflow.incident_id,
        diagnosis_id=workflow.diagnosis_id, patch_id=workflow.patch_id,
        verification_id=workflow.verification_id, status=workflow.status,
        stage=workflow.stage, error=workflow.error,
        retry_count=workflow.retry_count, started_at=workflow.started_at,
        completed_at=workflow.completed_at, created_at=workflow.created_at,
        updated_at=workflow.updated_at,
        approval=_approval_response(approval) if approval else None,
        executions=[_execution_response(r) for r in _executions(db, workflow.id)],
    )


def _get_incident_or_404(db: Session, incident_id: str) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident '{incident_id}' not found.",
        )
    return incident


def _get_workflow_or_404(db: Session, workflow_id: str) -> Workflow:
    workflow = db.get(Workflow, workflow_id)
    if workflow is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workflow '{workflow_id}' not found.",
        )
    return workflow


def _conflict(exc: WorkflowStateError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@incidents_router.post(
    "/{incident_id}/workflows",
    response_model=WorkflowDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Start a Supervisor workflow for an incident",
)
def start_workflow(
    incident_id: str, db: Session = Depends(get_db)
) -> WorkflowDetailResponse:
    """Create and run a workflow. 409 if one is already active."""
    incident = _get_incident_or_404(db, incident_id)
    agent = get_supervisor_agent()
    try:
        workflow = agent.create_workflow(db, incident)
    except DuplicateActiveWorkflowError as exc:
        raise _conflict(exc) from exc
    workflow = agent.run(db, workflow, incident)
    event_bus.broadcast_sync(
        "workflow.progress",
        {"workflow_id": workflow.id, "incident_id": workflow.incident_id,
         "status": workflow.status, "stage": workflow.stage},
    )
    if workflow.diagnosis_id:
        event_bus.broadcast_sync(
            "diagnosis.completed",
            {"incident_id": workflow.incident_id, "diagnosis_id": workflow.diagnosis_id,
             "workflow_id": workflow.id, "status": "completed"},
        )
    if workflow.patch_id:
        event_bus.broadcast_sync(
            "patch.proposed",
            {"incident_id": workflow.incident_id, "patch_id": workflow.patch_id,
             "workflow_id": workflow.id, "status": "pending_review"},
        )
    if workflow.verification_id:
        verification = db.get(Verification, workflow.verification_id)
        event_bus.broadcast_sync(
            "verification.completed",
            {"verification_id": workflow.verification_id,
             "patch_id": workflow.patch_id, "incident_id": workflow.incident_id,
             "workflow_id": workflow.id,
             "status": verification.status if verification else workflow.status},
        )
    return _detail(db, workflow)


@incidents_router.get(
    "/{incident_id}/workflows",
    response_model=list[WorkflowResponse],
    summary="List workflows for an incident (newest first)",
)
def list_incident_workflows(
    incident_id: str, db: Session = Depends(get_db)
) -> list[Workflow]:
    _get_incident_or_404(db, incident_id)
    return (
        db.query(Workflow)
        .filter(Workflow.incident_id == incident_id)
        .order_by(Workflow.created_at.desc())
        .all()
    )


@workflows_router.get(
    "",
    response_model=list[WorkflowResponse],
    summary="List workflows (newest first)",
)
def list_workflows(
    incident_id: str | None = Query(default=None),
    workflow_status: WorkflowStatus | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
) -> list[Workflow]:
    query = db.query(Workflow)
    if incident_id is not None:
        query = query.filter(Workflow.incident_id == incident_id)
    if workflow_status is not None:
        query = query.filter(Workflow.status == workflow_status)
    return query.order_by(Workflow.created_at.desc()).all()


@workflows_router.get(
    "/{workflow_id}",
    response_model=WorkflowDetailResponse,
    summary="Retrieve one workflow with agent executions and decision",
)
def get_workflow(
    workflow_id: str, db: Session = Depends(get_db)
) -> WorkflowDetailResponse:
    return _detail(db, _get_workflow_or_404(db, workflow_id))


@workflows_router.get(
    "/{workflow_id}/history",
    response_model=WorkflowHistoryResponse,
    summary="Retrieve persisted workflow transitions and executions",
)
def get_workflow_history(
    workflow_id: str, db: Session = Depends(get_db)
) -> WorkflowHistoryResponse:
    workflow = _get_workflow_or_404(db, workflow_id)
    return WorkflowHistoryResponse(
        workflow_id=workflow.id,
        status=workflow.status,
        transitions=[_transition_response(r) for r in _transitions(db, workflow.id)],
        executions=[_execution_response(r) for r in _executions(db, workflow.id)],
    )


@workflows_router.get(
    "/{workflow_id}/report",
    response_model=WorkflowReportResponse,
    summary="Final incident response report for a workflow",
)
def get_workflow_report(
    workflow_id: str, db: Session = Depends(get_db)
) -> WorkflowReportResponse:
    """Assemble the final report from persisted Phase 2-5 records."""
    workflow = _get_workflow_or_404(db, workflow_id)
    incident = db.get(Incident, workflow.incident_id)
    diagnosis = db.get(Diagnosis, workflow.diagnosis_id) if workflow.diagnosis_id else None
    patch = db.get(PatchProposal, workflow.patch_id) if workflow.patch_id else None
    verification = (
        db.get(Verification, workflow.verification_id)
        if workflow.verification_id else None
    )
    approval = _approval(db, workflow.id)
    outcome = {
        "awaiting_approval": "Verified in isolation; awaiting explicit human approval. Nothing applied or deployed.",
        "approved": "Human approved the verified patch. Approval only records the decision; nothing applied or deployed by SentinelOps.",
        "rejected": "Human rejected the verified patch. Nothing applied or deployed.",
        "verification_failed": "Verification did not pass; approval is blocked and nothing was applied.",
        "failed": f"Workflow failed: {workflow.error or 'agent failure'}",
        "cancelled": "Workflow cancelled before completion.",
    }.get(workflow.status, f"Workflow is '{workflow.status}'.")
    return WorkflowReportResponse(
        workflow=_detail(db, workflow),
        incident=IncidentResponse.model_validate(incident) if incident else None,
        diagnosis=_diagnosis_response(diagnosis) if diagnosis else None,
        patch=_patch_response(patch) if patch else None,
        verification=_verification_response(verification) if verification else None,
        approval=_approval_response(approval) if approval else None,
        outcome=outcome,
        production_patch_applied=False,
        deployed=False,
        generated_at=datetime.now(timezone.utc),
    )


@workflows_router.post(
    "/{workflow_id}/approve",
    response_model=WorkflowDetailResponse,
    summary="Approve a verified patch (records decision only)",
)
def approve_workflow(
    workflow_id: str, payload: ApprovalRequest, db: Session = Depends(get_db)
) -> WorkflowDetailResponse:
    workflow = _get_workflow_or_404(db, workflow_id)
    try:
        get_supervisor_agent().approve(
            db, workflow, reviewer=payload.reviewer, comment=payload.comment
        )
    except WorkflowStateError as exc:
        raise _conflict(exc) from exc
    db.refresh(workflow)
    event_bus.broadcast_sync(
        "workflow.approved",
        {"workflow_id": workflow.id, "incident_id": workflow.incident_id,
         "status": workflow.status, "decision": "approved",
         "reviewer": payload.reviewer},
    )
    event_bus.broadcast_sync(
        "workflow.progress",
        {"workflow_id": workflow.id, "incident_id": workflow.incident_id,
         "status": workflow.status, "stage": workflow.stage},
    )
    return _detail(db, workflow)


@workflows_router.post(
    "/{workflow_id}/reject",
    response_model=WorkflowDetailResponse,
    summary="Reject a verified patch (records decision only)",
)
def reject_workflow(
    workflow_id: str, payload: ApprovalRequest, db: Session = Depends(get_db)
) -> WorkflowDetailResponse:
    workflow = _get_workflow_or_404(db, workflow_id)
    try:
        get_supervisor_agent().reject(
            db, workflow, reviewer=payload.reviewer, comment=payload.comment
        )
    except WorkflowStateError as exc:
        raise _conflict(exc) from exc
    db.refresh(workflow)
    event_bus.broadcast_sync(
        "workflow.rejected",
        {"workflow_id": workflow.id, "incident_id": workflow.incident_id,
         "status": workflow.status, "decision": "rejected",
         "reviewer": payload.reviewer},
    )
    event_bus.broadcast_sync(
        "workflow.progress",
        {"workflow_id": workflow.id, "incident_id": workflow.incident_id,
         "status": workflow.status, "stage": workflow.stage},
    )
    return _detail(db, workflow)


@workflows_router.post(
    "/{workflow_id}/cancel",
    response_model=WorkflowDetailResponse,
    summary="Cancel a non-terminal workflow",
)
def cancel_workflow(
    workflow_id: str, db: Session = Depends(get_db)
) -> WorkflowDetailResponse:
    workflow = _get_workflow_or_404(db, workflow_id)
    try:
        get_supervisor_agent().cancel(db, workflow)
    except WorkflowStateError as exc:
        raise _conflict(exc) from exc
    db.refresh(workflow)
    event_bus.broadcast_sync(
        "workflow.progress",
        {"workflow_id": workflow.id, "incident_id": workflow.incident_id,
         "status": workflow.status, "stage": workflow.stage},
    )
    return _detail(db, workflow)


@workflows_router.post(
    "/{workflow_id}/retry",
    response_model=WorkflowDetailResponse,
    summary="Retry a failed workflow from preserved results",
)
def retry_workflow(
    workflow_id: str, db: Session = Depends(get_db)
) -> WorkflowDetailResponse:
    workflow = _get_workflow_or_404(db, workflow_id)
    incident = db.get(Incident, workflow.incident_id)
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident '{workflow.incident_id}' for workflow '{workflow_id}' not found.",
        )
    try:
        workflow = get_supervisor_agent().retry(db, workflow, incident)
    except WorkflowStateError as exc:
        raise _conflict(exc) from exc
    event_bus.broadcast_sync(
        "workflow.progress",
        {"workflow_id": workflow.id, "incident_id": workflow.incident_id,
         "status": workflow.status, "stage": workflow.stage},
    )
    return _detail(db, workflow)
