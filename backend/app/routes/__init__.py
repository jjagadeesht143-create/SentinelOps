"""API routers package."""

from app.routes.health import router as health_router
from app.routes.incidents import router as incidents_router

__all__ = ["health_router", "incidents_router"]
