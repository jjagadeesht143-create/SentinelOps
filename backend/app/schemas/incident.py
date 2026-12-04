"""Pydantic schemas for incidents."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class IncidentResponse(BaseModel):
    """Public representation of an incident."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    filename: str
    error_type: str
    error_message: str
    traceback: str | None = None
    status: str
    severity: str
    created_at: datetime


class IncidentListResponse(BaseModel):
    """Wrapper for a list of incidents (kept simple for Phase 1)."""

    total: int
    items: list[IncidentResponse]


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str


class RootResponse(BaseModel):
    message: str
    service: str
    version: str
    docs: str
