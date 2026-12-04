"""SentinelOps FastAPI application entry point.

Phase 1: backend foundation + manual log upload.
Phase 2: Diagnoser Agent (root-cause diagnosis, no automatic code fixing).
Phase 3: Fixer Agent (patch proposals for human review; never applied).
Run with:  uvicorn app.main:app --reload --port 8000
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.database import init_db
from app.routes.diagnoses import router as diagnoses_router
from app.routes.health import router as health_router
from app.routes.incidents import router as incidents_router
from app.routes.patches import incidents_router as patch_incidents_router
from app.routes.patches import patches_router
from app.schemas.incident import RootResponse


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Create tables and the uploads directory on startup."""
    init_db()
    yield


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description=(
        "SentinelOps — Multi-Agent Incident Response Copilot (Phase 1: "
        "backend foundation with manual log upload; Phase 2: Diagnoser "
        "Agent for root-cause diagnosis; Phase 3: Fixer Agent for patch "
        "proposals). Diagnoses explain errors with evidence and confidence; "
        "patch proposals are for human review only and are never applied "
        "or verified automatically."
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


@app.get("/", response_model=RootResponse, tags=["root"])
def root() -> RootResponse:
    """Homepage / service index."""
    return RootResponse(
        message="Welcome to SentinelOps — Multi-Agent Incident Response Copilot",
        service=settings.app_name,
        version=settings.app_version,
        docs="/docs",
    )
