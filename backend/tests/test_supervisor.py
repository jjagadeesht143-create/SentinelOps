"""Unit tests for the Phase 5 Supervisor state machine and approval gate."""

import uuid

import pytest

from app.agents.supervisor import (
    ALLOWED_TRANSITIONS,
    DuplicateActiveWorkflowError,
    SupervisorAgent,
    WorkflowStateError,
    ensure_transition,
)
from app.database import SessionLocal
from app.models.diagnosis import Diagnosis
from app.models.incident import Incident
from app.models.patch import PatchProposal
from app.models.verification import Verification
from app.models.workflow import Workflow, WorkflowApproval

REQUIRED_STATES = {
    "pending", "diagnosing", "diagnosed", "generating_patch",
    "patch_generated", "verifying", "verified", "verification_failed",
    "awaiting_approval", "approved", "rejected", "failed", "cancelled",
}


def test_workflow_state_vocabulary_is_complete():
    assert set(ALLOWED_TRANSITIONS) == REQUIRED_STATES
    # Terminal states allow no outgoing transitions.
    for state in ("approved", "rejected", "cancelled"):
        assert ALLOWED_TRANSITIONS[state] == frozenset()


def test_happy_path_transition_sequence_is_allowed():
    sequence = [
        "pending", "diagnosing", "diagnosed", "generating_patch",
        "patch_generated", "verifying", "verified", "awaiting_approval",
        "approved",
    ]
    for current, target in zip(sequence, sequence[1:]):
        ensure_transition(current, target)  # must not raise


@pytest.mark.parametrize(
    "current,target",
    [
        ("pending", "approved"),
        ("pending", "verified"),
        ("diagnosing", "awaiting_approval"),
        ("verified", "approved"),  # must pass through awaiting_approval
        ("verification_failed", "awaiting_approval"),
        ("verification_failed", "approved"),
        ("failed", "approved"),
        ("approved", "cancelled"),
        ("rejected", "approved"),
        ("cancelled", "diagnosing"),
        ("awaiting_approval", "verified"),
    ],
)
def test_invalid_transitions_are_rejected(current, target):
    with pytest.raises(WorkflowStateError):
        ensure_transition(current, target)


def _seed_workflow(verification_status: str, workflow_status: str = "awaiting_approval"):
    """Persist incident/diagnosis/patch/verification/workflow rows."""
    db = SessionLocal()
    try:
        incident = Incident(
            id=str(uuid.uuid4()), filename="unit.log",
            stored_filename=f"{uuid.uuid4().hex}.log",
            error_type="SyntaxError", error_message="invalid syntax",
            traceback=None, status="diagnosed", severity="high",
        )
        db.add(incident)
        db.flush()
        diagnosis = Diagnosis(
            id=str(uuid.uuid4()), incident_id=incident.id, provider="offline",
            status="completed", category="syntax_error",
            root_cause="bad syntax", explanation="bad syntax",
            confidence=0.9, severity="high", error_type="SyntaxError",
            affected_file="broken.py", affected_line=2,
        )
        db.add(diagnosis)
        db.flush()
        patch = PatchProposal(
            id=str(uuid.uuid4()), incident_id=incident.id,
            diagnosis_id=diagnosis.id, provider="offline",
            status="pending_review", affected_file="broken.py",
            affected_line=2, problem_description="p",
            root_cause_explanation="r", proposed_diff="diff",
            diff_available=True, suggested_fix="s", change_explanation="c",
        )
        db.add(patch)
        db.flush()
        verification = Verification(
            id=str(uuid.uuid4()), patch_id=patch.id,
            incident_id=incident.id, status=verification_status,
            stage="complete" if verification_status == "passed" else "checks",
            summary="s", error=None if verification_status == "passed" else "boom",
        )
        db.add(verification)
        db.flush()
        workflow = Workflow(
            id=str(uuid.uuid4()), incident_id=incident.id,
            diagnosis_id=diagnosis.id, patch_id=patch.id,
            verification_id=verification.id, status=workflow_status,
            stage="approval",
        )
        db.add(workflow)
        db.commit()
        return workflow.id
    finally:
        db.close()


@pytest.mark.parametrize("bad_status", ["failed", "inconclusive"])
def test_approval_blocked_for_failed_or_inconclusive_verification(bad_status):
    workflow_id = _seed_workflow(bad_status)
    db = SessionLocal()
    try:
        workflow = db.get(Workflow, workflow_id)
        with pytest.raises(WorkflowStateError, match="not 'passed'"):
            SupervisorAgent().approve(db, workflow, reviewer="alice")
        db.rollback()
        assert db.get(Workflow, workflow_id).status == "awaiting_approval"
        assert (
            db.query(WorkflowApproval)
            .filter(WorkflowApproval.workflow_id == workflow_id)
            .count()
            == 0
        )
    finally:
        db.close()


def test_approval_records_decision_without_applying_patch():
    workflow_id = _seed_workflow("passed")
    db = SessionLocal()
    try:
        workflow = db.get(Workflow, workflow_id)
        approval = SupervisorAgent().approve(
            db, workflow, reviewer="alice", comment="looks good"
        )
        assert approval.decision == "approved"
        assert approval.patch_id == workflow.patch_id
        assert approval.verification_id == workflow.verification_id
        assert db.get(Workflow, workflow_id).status == "approved"
        patch = db.get(PatchProposal, workflow.patch_id)
        assert patch.status == "pending_review"  # never applied by approval
        with pytest.raises(WorkflowStateError):
            SupervisorAgent().approve(db, workflow, reviewer="bob")
        with pytest.raises(WorkflowStateError):
            SupervisorAgent().reject(db, workflow, reviewer="bob")
    finally:
        db.close()


def test_duplicate_active_workflow_rejected_at_agent_level():
    db = SessionLocal()
    try:
        incident = Incident(
            id=str(uuid.uuid4()), filename="dup.log",
            stored_filename=f"{uuid.uuid4().hex}.log",
            error_type="ValueError", error_message="x", status="detected",
            severity="low",
        )
        db.add(incident)
        db.commit()
        agent = SupervisorAgent()
        workflow = agent.create_workflow(db, incident)
        with pytest.raises(DuplicateActiveWorkflowError):
            agent.create_workflow(db, incident)
        agent.cancel(db, workflow)  # cleanup: terminal, blocks nothing later
        assert db.get(Workflow, workflow.id).status == "cancelled"
        with pytest.raises(WorkflowStateError):
            agent.cancel(db, workflow)
    finally:
        db.close()
