"""Verification report ORM model (Phase 4).

Each verification run for a patch proposal is one row. The full command
results (argv, exit codes, stdout/stderr, durations) are stored as JSON
text, mirroring the Phase 2/3 persistence style.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Verification(Base):
    """A persisted verification report for one patch proposal."""

    __tablename__ = "verifications"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    patch_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("patch_proposals.id"), nullable=False, index=True
    )
    incident_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("incidents.id"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    stage: Mapped[str] = mapped_column(String(30), nullable=False, default="validation")
    isolation_backend: Mapped[str] = mapped_column(String(50), nullable=False, default="none")
    isolation_level: Mapped[str] = mapped_column(String(30), nullable=False, default="none")
    patch_applied: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    commands_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    def __repr__(self) -> str:
        return (
            f"<Verification id={self.id!r} patch_id={self.patch_id!r} "
            f"status={self.status!r}>"
        )
