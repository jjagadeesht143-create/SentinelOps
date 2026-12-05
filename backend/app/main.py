"""SentinelOps FastAPI application entry point.

Phase 1: backend foundation + manual log upload.
Phase 2: Diagnoser Agent (root-cause diagnosis, no automatic code fixing).
Phase 3: Fixer Agent (patch proposals for human review; never applied).
Phase 4: Verifier Agent (isolated patch verification; originals untouched).
Phase 5: Supervisor Agent (orchestration + mandatory human approval gate).
Phase 6: live log monitoring, WebSocket events and dashboard APIs.
Run with:  uvicorn app.main:app --reload --port 8000
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.database import init_db
from app.routes.dashboard import router as dashboard_router
from app.routes.diagnoses import router as diagnoses_router
from app.routes.events import router as events_router
from app.routes.health import router as health_router
from app.routes.incidents import router as incidents_router
from app.routes.monitoring import router as monitoring_router
from app.routes.patches import incidents_router as patch_incidents_router
from app.routes.patches import patches_router
from app.routes.verifications import patches_router as verification_patches_router
from app.routes.verifications import verifications_router
from app.routes.workflows import incidents_router as workflow_incidents_router
from app.routes.workflows import workflows_router
from app.schemas.incident import RootResponse


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Create tables and the uploads directory on startup."""
    init_db()
    from app.services.log_monitor import log_monitor

    if settings.monitor_enabled:
        await log_monitor.start()
    try:
        yield
    finally:
        if log_monitor.is_running:
            await log_monitor.stop()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description=(
        "SentinelOps — Multi-Agent Incident Response Copilot (Phase 1: "
        "backend foundation with manual log upload; Phase 2: Diagnoser "
        "Agent for root-cause diagnosis; Phase 3: Fixer Agent for patch "
        "proposals; Phase 4: Verifier Agent; Phase 5: Supervisor Agent; "
        "Phase 6: live monitoring, real-time events and dashboard). "
        "Patch proposals are for human review only; verification runs in an "
        "isolated workspace and never modifies original project files. "
        "Human approval records a decision only and never deploys anything."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(incidents_router)
app.include_router(diagnoses_router)
app.include_router(patch_incidents_router)
app.include_router(patches_router)
app.include_router(verification_patches_router)
app.include_router(verifications_router)
app.include_router(workflow_incidents_router)
app.include_router(workflows_router)
app.include_router(monitoring_router)
app.include_router(dashboard_router)
app.include_router(events_router)


@app.get("/", response_model=RootResponse, tags=["root"])
def root() -> RootResponse:
    """Homepage / service index."""
    return RootResponse(
        message="Welcome to SentinelOps — Multi-Agent Incident Response Copilot",
        service=settings.app_name,
        version=settings.app_version,
        docs="/docs",
    )
