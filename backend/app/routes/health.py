"""Health-check route."""

from __future__ import annotations

from fastapi import APIRouter

from app.config import settings
from app.schemas.incident import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health_check() -> HealthResponse:
    """Return service health. Used by tests and uptime checks."""
    return HealthResponse(
        status="healthy",
        service=settings.app_name,
        version=settings.app_version,
    )
