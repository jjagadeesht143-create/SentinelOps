"""Incident ORM model."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Incident(Base):
    """A detected software incident created from an uploaded log."""

    __tablename__ = "incidents"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    # Original filename as provided by the user (sanitised for display)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    # Safe unique filename actually used on disk inside uploads/
    stored_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    error_type: Mapped[str] = mapped_column(String(100), nullable=False, default="UnknownError")
    error_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    traceback: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="detected")
    severity: Mapped[str] = mapped_column(String(20), nullable=False, default="low")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    def __repr__(self) -> str:
        return f"<Incident id={self.id!r} error_type={self.error_type!r} status={self.status!r}>"
