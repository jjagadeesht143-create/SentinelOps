"""Pydantic schemas for Phase 6 monitoring and dashboard APIs."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class MonitoredSourceResponse(BaseModel):
    source_id: str
    label: str
    path: str
    status: str
    last_error: str | None = None
    last_poll_at: datetime | None = None
    offset: int = 0
    incidents_created: int = 0
    events_detected: int = 0
    duplicates_skipped: int = 0


class MonitoringStatusResponse(BaseModel):
    running: bool
    enabled: bool
    started_at: datetime | None = None
    last_poll_at: datetime | None = None
    last_error: str | None = None
    poll_interval_seconds: float
    source_count: int
    sources: list[MonitoredSourceResponse] = Field(default_factory=list)
    total_incidents_created: int = 0
    total_duplicates_skipped: int = 0
    websocket_connections: int = 0


class MonitoringEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    source_id: str
    source_label: str
    event_type: str
    incident_id: str | None = None
    error_type: str | None = None
    severity: str | None = None
    message: str
    detail: str | None = None
    created_at: datetime


class PollResponse(BaseModel):
    incidents_created: int = 0
    events_detected: int = 0
    duplicates_skipped: int = 0
    errors: list[str] = Field(default_factory=list)


class OverviewResponse(BaseModel):
    total_incidents: int
    open_incidents: int
    critical_high_incidents: int
    verified_fixes: int
    pending_approvals: int
    total_workflows: int
    monitoring_running: bool
    recent_incidents: list[dict] = Field(default_factory=list)
    recent_workflows: list[dict] = Field(default_factory=list)


class AnalyticsResponse(BaseModel):
    total_incidents: int
    severity_distribution: dict[str, int]
    status_distribution: dict[str, int]
    category_distribution: dict[str, int]
    verification_stats: dict[str, int]
    workflow_stats: dict[str, int]
    incidents_by_day: list[dict] = Field(default_factory=list)
    approval_stats: dict[str, int] = Field(default_factory=dict)
