"""Diagnosis ORM model (Phase 2).

One incident can have several diagnoses over time (re-diagnosis history);
the API returns the most recent one. The full evidence/checks lists are
stored as JSON text to keep the SQLite schema simple.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Diagnosis(Base):
    """A persisted root-cause diagnosis for an incident."""

    __tablename__ = "diagnoses"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    incident_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("incidents.id"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False, default="offline")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="completed")
    category: Mapped[str] = mapped_column(String(50), nullable=False, default="unknown")
    root_cause: Mapped[str] = mapped_column(Text, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    severity: Mapped[str] = mapped_column(String(20), nullable=False, default="low")
    error_type: Mapped[str] = mapped_column(String(100), nullable=False, default="UnknownError")
    affected_file: Mapped[str | None] = mapped_column(String(500), nullable=True)
    affected_line: Mapped[int | None] = mapped_column(nullable=True)
    evidence_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    missing_context_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    suggested_checks_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    def __repr__(self) -> str:
        return (
            f"<Diagnosis id={self.id!r} incident_id={self.incident_id!r} "
            f"category={self.category!r} confidence={self.confidence!r}>"
        )
