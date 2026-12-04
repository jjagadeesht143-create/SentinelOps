"""Workflow ORM models (Phase 5 — Supervisor Agent).

Four tables keep the orchestration fully auditable:

- ``workflows`` — one supervised run for an incident, linking the exact
  diagnosis / patch proposal / verification report it produced.
- ``workflow_executions`` — one row per agent attempt (including retries
  and steps skipped on resume because a previous result was preserved).
- ``workflow_transitions`` — append-only workflow state history.
- ``workflow_approvals`` — the single human decision for a workflow
  (unique per workflow, so duplicate/conflicting decisions cannot be
  recorded twice).

Approval never applies or deploys a patch; it only records the decision.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Workflow(Base):
    """One Supervisor-orchestrated workflow for an incident."""

    __tablename__ = "workflows"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    incident_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("incidents.id"), nullable=False, index=True
    )
    diagnosis_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("diagnoses.id"), nullable=True, index=True
    )
    patch_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("patch_proposals.id"), nullable=True, index=True
    )
    verification_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("verifications.id"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")
    stage: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    def __repr__(self) -> str:
        return (
            f"<Workflow id={self.id!r} incident_id={self.incident_id!r} "
            f"status={self.status!r}>"
        )


class WorkflowExecution(Base):
    """One agent execution attempt inside a workflow."""

    __tablename__ = "workflow_executions"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    workflow_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflows.id"), nullable=False, index=True
    )
    agent_name: Mapped[str] = mapped_column(String(50), nullable=False)
    stage: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running")
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    result_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class WorkflowTransition(Base):
    """One persisted workflow state transition (append-only history)."""

    __tablename__ = "workflow_transitions"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    workflow_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflows.id"), nullable=False, index=True
    )
    from_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    to_status: Mapped[str] = mapped_column(String(30), nullable=False)
    stage: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")
    actor: Mapped[str] = mapped_column(String(100), nullable=False, default="supervisor")
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class WorkflowApproval(Base):
    """The single human approval/rejection decision for a workflow."""

    __tablename__ = "workflow_approvals"
    __table_args__ = (UniqueConstraint("workflow_id", name="uq_workflow_approval"),)

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    workflow_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflows.id"), nullable=False, index=True
    )
    patch_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("patch_proposals.id"), nullable=False, index=True
    )
    verification_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("verifications.id"), nullable=False, index=True
    )
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    reviewer: Mapped[str] = mapped_column(String(255), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
