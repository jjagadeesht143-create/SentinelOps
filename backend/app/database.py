"""SQLAlchemy database setup (SQLite for Phase 1)."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import BACKEND_DIR, settings


def _resolve_sqlite_url(url: str) -> str:
    """Resolve a relative SQLite path against the backend directory."""
    prefix = "sqlite:///./"
    if url.startswith(prefix):
        relative = url[len(prefix):]
        absolute = (BACKEND_DIR / relative).resolve()
        return f"sqlite:///{absolute.as_posix()}"
    return url


_database_url = _resolve_sqlite_url(settings.database_url)

_connect_args = (
    {"check_same_thread": False} if _database_url.startswith("sqlite") else {}
)

engine = create_engine(_database_url, connect_args=_connect_args)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """Base class for all ORM models."""


def init_db() -> None:
    """Create all tables and ensure the upload directory exists."""
    # Import models so they are registered on Base.metadata
    from app.models import diagnosis, incident, monitoring, patch, verification, workflow  # noqa: F401

    Base.metadata.create_all(bind=engine)
    settings.upload_path.mkdir(parents=True, exist_ok=True)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency that yields a DB session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
