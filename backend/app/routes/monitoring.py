"""Live monitoring routes (Phase 6A).

No endpoint accepts a filesystem path: sources come only from server
configuration (``SENTINELOPS_MONITOR_LOG_PATHS``). Start/stop are
idempotent and operate on the single shared poller.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.monitoring import MonitoringEvent
from app.schemas.monitoring import (
    MonitoringEventResponse,
    MonitoringStatusResponse,
    PollResponse,
)
from app.services.log_monitor import log_monitor

router = APIRouter(prefix="/api/v1/monitoring", tags=["monitoring"])


@router.get("/status", response_model=MonitoringStatusResponse, summary="Live monitoring status")
def monitoring_status() -> dict:
    return log_monitor.get_status()


@router.get("/sources", summary="Configured log sources")
def monitoring_sources() -> dict:
    status = log_monitor.get_status()
    return {"sources": status["sources"], "source_count": status["source_count"]}


@router.get("/events", response_model=list[MonitoringEventResponse], summary="Recent monitoring events")
def monitoring_events(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[MonitoringEvent]:
    return (
        db.query(MonitoringEvent)
        .order_by(MonitoringEvent.created_at.desc())
        .limit(limit)
        .all()
    )


@router.post("/start", response_model=MonitoringStatusResponse, summary="Start live monitoring")
async def monitoring_start() -> dict:
    return await log_monitor.start()


@router.post("/stop", response_model=MonitoringStatusResponse, summary="Stop live monitoring")
async def monitoring_stop() -> dict:
    return await log_monitor.stop()


@router.post("/poll", response_model=PollResponse, summary="Run one bounded monitoring poll")
def monitoring_poll(db: Session = Depends(get_db)) -> PollResponse:
    result = log_monitor.poll_once(db)
    return PollResponse(
        incidents_created=result.incidents_created,
        events_detected=result.events_detected,
        duplicates_skipped=result.duplicates_skipped,
        errors=result.errors,
    )
