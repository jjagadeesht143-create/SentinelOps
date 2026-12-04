"""Patch proposal ORM model (Phase 3).

Proposals are review artefacts only: ``status`` starts (and stays, in
Phase 3) at ``pending_review``. Nothing here is ever applied to source
files. One incident/diagnosis can have several proposals over time; the
API returns the most recent one per incident.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PatchProposal(Base):
    """A persisted, human-reviewable patch proposal."""

    __tablename__ = "patch_proposals"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    incident_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("incidents.id"), nullable=False, index=True
    )
    diagnosis_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("diagnoses.id"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False, default="offline")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending_review")
    affected_file: Mapped[str | None] = mapped_column(String(500), nullable=True)
    affected_line: Mapped[int | None] = mapped_column(nullable=True)
    problem_description: Mapped[str] = mapped_column(Text, nullable=False)
    root_cause_explanation: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_diff: Mapped[str | None] = mapped_column(Text, nullable=True)
    diff_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    suggested_fix: Mapped[str] = mapped_column(Text, nullable=False)
    change_explanation: Mapped[str] = mapped_column(Text, nullable=False)
    suggested_tests_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    def __repr__(self) -> str:
        return (
            f"<PatchProposal id={self.id!r} incident_id={self.incident_id!r} "
            f"status={self.status!r} diff_available={self.diff_available!r}>"
        )
