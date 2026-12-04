"""Supervisor Agent (Phase 5).

Coordinates the existing agents without duplicating their logic:

    incident -> DiagnoserAgent -> FixerAgent -> VerifierAgent
             -> human approval (mandatory) -> final report (read model)

Hard rules enforced here, server-side:

- A workflow is ``verified`` only when the Phase 4 verifier reports
  ``passed`` for the exact patch the workflow produced. ``failed`` and
  ``inconclusive`` verifications land in ``verification_failed`` and can
  never be approved through this workflow.
- Approval/rejection is an explicit human decision linked to the exact
  patch + verification report. It records the decision only: it never
  applies a patch, modifies source files, or deploys anything.
- One active workflow per incident; one human decision per workflow.
- Retries resume from preserved results (existing diagnosis/patch rows
  are reused, never deleted) and are capped by
  ``SENTINELOPS_SUPERVISOR_MAX_RETRIES``.
- Patches are executed only inside the Phase 4 Verifier Agent; the
  Supervisor never runs patch content itself.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.agents.diagnoser import DiagnoserAgent
from app.agents.fixer import FixerAgent
from app.agents.verifier import VerifierAgent
from app.config import settings
from app.models.diagnosis import Diagnosis
from app.models.patch import PatchProposal
from app.models.verification import Verification
from app.models.workflow import (
    Workflow,
    WorkflowApproval,
    WorkflowExecution,
    WorkflowTransition,
)

ACTIVE_STATUSES = frozenset(
    {
        "pending",
        "diagnosing",
        "diagnosed",
        "generating_patch",
        "patch_generated",
        "verifying",
        "verified",
        "awaiting_approval",
    }
)
TERMINAL_STATUSES = frozenset(
    {"approved", "rejected", "failed", "verification_failed", "cancelled"}
)

# Server-side state machine. Clients never supply states; every move the
# Supervisor or a human reviewer makes is checked against this table.
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"diagnosing", "cancelled", "failed"}),
    "diagnosing": frozenset({"diagnosed", "failed", "cancelled"}),
    "diagnosed": frozenset({"generating_patch", "failed", "cancelled"}),
    "generating_patch": frozenset({"patch_generated", "failed", "cancelled"}),
    "patch_generated": frozenset({"verifying", "failed", "cancelled"}),
    "verifying": frozenset(
        {"verified", "verification_failed", "failed", "cancelled"}
    ),
    "verified": frozenset({"awaiting_approval", "cancelled"}),
    "verification_failed": frozenset({"verifying"}),  # controlled retry only
    "awaiting_approval": frozenset({"approved", "rejected", "cancelled"}),
    "failed": frozenset({"diagnosing", "generating_patch", "verifying"}),
    "approved": frozenset(),
    "rejected": frozenset(),
    "cancelled": frozenset(),
}


class WorkflowStateError(RuntimeError):
    """Raised for invalid/conflicting workflow state operations (-> 409)."""


class DuplicateActiveWorkflowError(WorkflowStateError):
    """Raised when an incident already has an active workflow (-> 409)."""


def ensure_transition(current: str, target: str) -> None:
    allowed = ALLOWED_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise WorkflowStateError(
            f"Invalid workflow transition '{current}' -> '{target}'."
        )


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SupervisorAgent:
    """Orchestrates Diagnoser -> Fixer -> Verifier with persistence."""

    def __init__(self, diagnoser=None, fixer=None, verifier=None) -> None:
        self._diagnoser = diagnoser or DiagnoserAgent()
        self._fixer = fixer or FixerAgent()
        self._verifier = verifier or VerifierAgent()

    # -- low-level persistence helpers --------------------------------------
    def _transition(
        self,
        db: Session,
        workflow: Workflow,
        target: str,
        *,
        stage: str,
        actor: str = "supervisor",
        detail: str | None = None,
    ) -> None:
        ensure_transition(workflow.status, target)
        previous = workflow.status
        workflow.status = target
        workflow.stage = stage
        workflow.updated_at = _utcnow()
        if target in TERMINAL_STATUSES:
            workflow.completed_at = _utcnow()
        db.add(
            WorkflowTransition(
                id=str(uuid.uuid4()),
                workflow_id=workflow.id,
                from_status=previous,
                to_status=target,
                stage=stage,
                actor=actor,
                detail=detail,
            )
        )
        db.flush()

    def _start_execution(
        self, db: Session, workflow: Workflow, agent_name: str, stage: str
    ) -> WorkflowExecution:
        attempt = (
            db.query(WorkflowExecution)
            .filter(
                WorkflowExecution.workflow_id == workflow.id,
                WorkflowExecution.agent_name == agent_name,
            )
            .count()
            + 1
        )
        row = WorkflowExecution(
            id=str(uuid.uuid4()),
            workflow_id=workflow.id,
            agent_name=agent_name,
            stage=stage,
            status="running",
            attempt=attempt,
            started_at=_utcnow(),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    @staticmethod
    def _finish_execution(
        row: WorkflowExecution,
        status: str,
        *,
        result_id: str | None = None,
        error: str | None = None,
        started_monotonic: float,
    ) -> None:
        row.status = status
        row.result_id = result_id
        row.error = error
        row.completed_at = _utcnow()
        row.duration_ms = int((time.monotonic() - started_monotonic) * 1000)

    def _record_skipped(
        self, db: Session, workflow: Workflow, agent_name: str, stage: str, result_id: str
    ) -> None:
        """Record that a preserved earlier result is reused (retry resume)."""
        now = _utcnow()
        db.add(
            WorkflowExecution(
                id=str(uuid.uuid4()),
                workflow_id=workflow.id,
                agent_name=agent_name,
                stage=stage,
                status="skipped",
                attempt=(
                    db.query(WorkflowExecution)
                    .filter(
                        WorkflowExecution.workflow_id == workflow.id,
                        WorkflowExecution.agent_name == agent_name,
                    )
                    .count()
                    + 1
                ),
                result_id=result_id,
                error=None,
                started_at=now,
                completed_at=now,
                duration_ms=0,
            )
        )
        db.flush()

    def _fail(
        self, db: Session, workflow: Workflow, error: str, *, stage: str
    ) -> Workflow:
        workflow.error = error
        self._transition(
            db, workflow, "failed", stage=stage, detail=error
        )
        db.commit()
        db.refresh(workflow)
        return workflow

    # -- creation -------------------------------------------------------------
    def create_workflow(self, db: Session, incident) -> Workflow:
        active = (
            db.query(Workflow)
            .filter(
                Workflow.incident_id == incident.id,
                Workflow.status.in_(sorted(ACTIVE_STATUSES)),
            )
            .order_by(Workflow.created_at.desc())
            .first()
        )
        if active is not None:
            raise DuplicateActiveWorkflowError(
                f"Incident '{incident.id}' already has active workflow "
                f"'{active.id}' (status '{active.status}'). Concurrent "
                "workflows for one incident are not supported."
            )
        now = _utcnow()
        workflow = Workflow(
            id=str(uuid.uuid4()),
            incident_id=incident.id,
            status="pending",
            stage="pending",
            started_at=now,
            created_at=now,
            updated_at=now,
        )
        db.add(workflow)
        db.flush()
        db.add(
            WorkflowTransition(
                id=str(uuid.uuid4()),
                workflow_id=workflow.id,
                from_status=None,
                to_status="pending",
                stage="pending",
                actor="supervisor",
                detail="Workflow created.",
            )
        )
        db.commit()
        db.refresh(workflow)
        return workflow

    # -- orchestration ----------------------------------------------------------
    def run(self, db: Session, workflow: Workflow, incident) -> Workflow:
        """Run/resume orchestration, preserving any earlier agent results."""
        if workflow.diagnosis_id is None:
            if not self._run_diagnoser(db, workflow, incident):
                return workflow
        else:
            self._record_skipped(
                db, workflow, "diagnoser", "diagnosis", workflow.diagnosis_id
            )
            db.commit()

        if workflow.patch_id is None:
            if not self._run_fixer(db, workflow, incident):
                return workflow
        else:
            self._record_skipped(
                db, workflow, "fixer", "patch_generation", workflow.patch_id
            )
            db.commit()

        self._run_verifier(db, workflow, incident)
        db.refresh(workflow)
        return workflow

    def _run_diagnoser(self, db: Session, workflow: Workflow, incident) -> bool:
        self._transition(db, workflow, "diagnosing", stage="diagnosis")
        db.commit()
        execution = self._start_execution(db, workflow, "diagnoser", "diagnosis")
        started = time.monotonic()
        try:
            result = self._diagnoser.diagnose(incident)
        except Exception as exc:  # agent failure: preserve, mark failed
            self._finish_execution(
                execution, "failed", error=f"{type(exc).__name__}: {exc}",
                started_monotonic=started,
            )
            db.add(execution)
            self._fail(
                db, workflow, f"Diagnoser failed: {type(exc).__name__}: {exc}",
                stage="diagnosis",
            )
            return False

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
            affected_file=(
                result.primary_location.file if result.primary_location else None
            ),
            affected_line=(
                result.primary_location.line if result.primary_location else None
            ),
            evidence_json=json.dumps([i.model_dump() for i in result.evidence]),
            missing_context_json=json.dumps(result.missing_context),
            suggested_checks_json=json.dumps(result.suggested_checks),
        )
        db.add(row)
        workflow.diagnosis_id = row.id
        if incident.status == "detected":
            incident.status = "diagnosed"
            db.add(incident)
        self._finish_execution(
            execution, "succeeded", result_id=row.id, started_monotonic=started
        )
        db.add(execution)
        self._transition(db, workflow, "diagnosed", stage="diagnosis")
        db.commit()
        return True

    def _run_fixer(self, db: Session, workflow: Workflow, incident) -> bool:
        self._transition(db, workflow, "generating_patch", stage="patch_generation")
        db.commit()
        execution = self._start_execution(db, workflow, "fixer", "patch_generation")
        started = time.monotonic()
        diagnosis = db.get(Diagnosis, workflow.diagnosis_id or "")
        if diagnosis is None:
            self._finish_execution(
                execution, "failed", error="diagnosis_missing",
                started_monotonic=started,
            )
            db.add(execution)
            self._fail(
                db, workflow,
                "Fixer cannot run: the workflow's diagnosis no longer exists.",
                stage="patch_generation",
            )
            return False
        try:
            result = self._fixer.propose(incident, diagnosis)
        except Exception as exc:
            self._finish_execution(
                execution, "failed", error=f"{type(exc).__name__}: {exc}",
                started_monotonic=started,
            )
            db.add(execution)
            self._fail(
                db, workflow, f"Fixer failed: {type(exc).__name__}: {exc}",
                stage="patch_generation",
            )
            return False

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
        workflow.patch_id = row.id
        self._finish_execution(
            execution, "succeeded", result_id=row.id, started_monotonic=started
        )
        db.add(execution)
        self._transition(db, workflow, "patch_generated", stage="patch_generation")
        db.commit()
        return True

    def _run_verifier(self, db: Session, workflow: Workflow, incident) -> bool:
        self._transition(db, workflow, "verifying", stage="verification")
        db.commit()
        execution = self._start_execution(db, workflow, "verifier", "verification")
        started = time.monotonic()
        patch = db.get(PatchProposal, workflow.patch_id or "")
        if patch is None:
            self._finish_execution(
                execution, "failed", error="patch_missing",
                started_monotonic=started,
            )
            db.add(execution)
            self._fail(
                db, workflow,
                "Verifier cannot run: the workflow's patch proposal no longer exists.",
                stage="verification",
            )
            return False

        row = Verification(
            id=str(uuid.uuid4()),
            patch_id=patch.id,
            incident_id=patch.incident_id,
            status="running",
            stage="validation",
        )
        db.add(row)
        workflow.verification_id = row.id
        db.commit()

        try:
            result = self._verifier.verify(patch, incident)
        except Exception as exc:
            row.status = "failed"
            row.stage = "isolation"
            row.summary = "Verifier raised unexpectedly; nothing was applied."
            row.error = f"{type(exc).__name__}: {exc}"
            db.add(row)
            self._finish_execution(
                execution, "failed", result_id=row.id,
                error=row.error, started_monotonic=started,
            )
            db.add(execution)
            self._fail(
                db, workflow, f"Verifier failed: {type(exc).__name__}: {exc}",
                stage="verification",
            )
            return False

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
        db.add(row)

        exec_status = {
            "passed": "succeeded",
            "failed": "failed",
            "inconclusive": "inconclusive",
        }.get(result.status, "failed")
        self._finish_execution(
            execution, exec_status, result_id=row.id,
            error=result.error if exec_status != "succeeded" else None,
            started_monotonic=started,
        )
        db.add(execution)

        if result.status == "passed":
            workflow.error = None
            self._transition(db, workflow, "verified", stage="verification")
            self._transition(
                db, workflow, "awaiting_approval", stage="approval",
                detail="Verification passed; explicit human approval is required.",
            )
            db.commit()
            return True

        # failed OR inconclusive: never verified, never approvable here.
        workflow.error = (
            f"Verification {result.status}: {result.error or result.summary}"
        )
        self._transition(
            db, workflow, "verification_failed", stage="verification",
            detail=workflow.error,
        )
        db.commit()
        return False

    # -- human decisions --------------------------------------------------------
    def _decide(
        self, db: Session, workflow: Workflow, *, decision: str,
        reviewer: str, comment: str | None,
    ) -> WorkflowApproval:
        if workflow.status != "awaiting_approval":
            raise WorkflowStateError(
                f"Workflow '{workflow.id}' is '{workflow.status}', not "
                "'awaiting_approval'; no human decision can be recorded."
            )
        existing = (
            db.query(WorkflowApproval)
            .filter(WorkflowApproval.workflow_id == workflow.id)
            .first()
        )
        if existing is not None:
            raise WorkflowStateError(
                f"Workflow '{workflow.id}' already has a human decision "
                f"('{existing.decision}' by '{existing.reviewer}'); "
                "duplicate or conflicting decisions are not allowed."
            )
        if not workflow.patch_id or not workflow.verification_id:
            raise WorkflowStateError(
                "Workflow has no linked patch/verification to decide on."
            )
        verification = db.get(Verification, workflow.verification_id)
        if verification is None or verification.patch_id != workflow.patch_id:
            raise WorkflowStateError(
                "Linked verification report does not match the workflow patch."
            )
        if verification.status != "passed":
            raise WorkflowStateError(
                f"Verification '{verification.id}' is '{verification.status}', "
                "not 'passed'; approval of failed or inconclusive "
                "verifications is forbidden."
            )
        patch = db.get(PatchProposal, workflow.patch_id)
        if patch is None or patch.incident_id != workflow.incident_id:
            raise WorkflowStateError(
                "Linked patch proposal does not match the workflow incident."
            )

        approval = WorkflowApproval(
            id=str(uuid.uuid4()),
            workflow_id=workflow.id,
            patch_id=workflow.patch_id,
            verification_id=workflow.verification_id,
            decision=decision,
            reviewer=reviewer,
            comment=comment,
        )
        db.add(approval)
        db.flush()
        target = "approved" if decision == "approved" else "rejected"
        self._transition(
            db, workflow, target, stage="approval",
            actor=f"human:{reviewer}",
            detail=comment or f"Human {decision}.",
        )
        db.commit()
        db.refresh(approval)
        return approval

    def approve(
        self, db: Session, workflow: Workflow, *, reviewer: str,
        comment: str | None = None,
    ) -> WorkflowApproval:
        """Record approval only. Never applies or deploys the patch."""
        return self._decide(
            db, workflow, decision="approved", reviewer=reviewer, comment=comment
        )

    def reject(
        self, db: Session, workflow: Workflow, *, reviewer: str,
        comment: str | None = None,
    ) -> WorkflowApproval:
        return self._decide(
            db, workflow, decision="rejected", reviewer=reviewer, comment=comment
        )

    # -- cancel / retry -----------------------------------------------------------
    def cancel(
        self, db: Session, workflow: Workflow, *, actor: str = "human"
    ) -> Workflow:
        if workflow.status in TERMINAL_STATUSES:
            raise WorkflowStateError(
                f"Workflow '{workflow.id}' is already '{workflow.status}' "
                "and cannot be cancelled."
            )
        self._transition(
            db, workflow, "cancelled", stage=workflow.stage, actor=actor,
            detail="Workflow cancelled before completion.",
        )
        db.commit()
        db.refresh(workflow)
        return workflow

    def retry(self, db: Session, workflow: Workflow, incident) -> Workflow:
        if workflow.status not in ("failed", "verification_failed"):
            raise WorkflowStateError(
                f"Workflow '{workflow.id}' is '{workflow.status}'; only "
                "'failed' or 'verification_failed' workflows can be retried."
            )
        if workflow.retry_count >= settings.supervisor_max_retries:
            raise WorkflowStateError(
                f"Workflow '{workflow.id}' has reached the retry limit "
                f"({settings.supervisor_max_retries})."
            )
        workflow.retry_count += 1
        workflow.error = None
        workflow.completed_at = None
        db.add(workflow)
        db.add(
            WorkflowTransition(
                id=str(uuid.uuid4()),
                workflow_id=workflow.id,
                from_status=workflow.status,
                to_status=workflow.status,
                stage=workflow.stage,
                actor="supervisor",
                detail=f"Retry {workflow.retry_count} requested; resuming "
                "from preserved agent results.",
            )
        )
        db.commit()
        return self.run(db, workflow, incident)
