"""Monitoring ORM model (Phase 6).

One row per monitoring observation: a detected incident, a skipped
duplicate, a rotation/truncation, a missing file or a read error. The
``dedup_fingerprint`` is unique so the same log event can never create
two incidents, even across restarts. Only redacted, bounded messages are
stored — never raw secrets from log files.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class MonitoringEvent(Base):
    """A persisted live-monitoring event or error."""

    __tablename__ = "monitoring_events"
    __table_args__ = (
        UniqueConstraint("dedup_fingerprint", name="uq_monitoring_dedup"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    source_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source_label: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    event_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    incident_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    dedup_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    severity: Mapped[str | None] = mapped_column(String(20), nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    def __repr__(self) -> str:
        return (
            f"<MonitoringEvent id={self.id!r} type={self.event_type!r} "
            f"source={self.source_id!r}>"
        )
