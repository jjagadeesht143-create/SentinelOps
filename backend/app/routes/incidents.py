"""Incident routes: secure log upload, listing and retrieval.

Security notes:
- Uploaded files are NEVER executed, imported or evaluated.
- Filenames are sanitised and stored under a generated unique name.
- Size (2 MB), extension (.log/.txt) and emptiness are validated
  before anything is written to disk or the database.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.incident import Incident
from app.schemas.incident import IncidentResponse
from app.services.event_bus import event_bus
from app.services.log_parser import parse_log_content

router = APIRouter(prefix="/api/v1/incidents", tags=["incidents"])

_SAFE_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]")
_UNDERSCORE_RUN_RE = re.compile(r"_+")


def sanitize_filename(raw_name: str | None) -> str:
    """Return a safe display filename derived from user input.

    Strips any directory components (``../../etc/passwd`` -> ``passwd``),
    replaces unsafe characters, and guards against empty/dot-only names.
    """
    if not raw_name:
        return "upload.log"
    # Path.name drops directory traversal components on both POSIX/Windows styles
    name = Path(raw_name.replace("\\", "/")).name
    name = _SAFE_CHARS_RE.sub("_", name)
    name = _UNDERSCORE_RUN_RE.sub("_", name)
    name = name.strip("._ ")
    if not name or name in {".", ".."}:
        return "upload.log"
    # Keep a reasonable length while preserving the extension
    if len(name) > 120:
        stem, dot, ext = name.rpartition(".")
        if dot and len(ext) <= 10:
            name = f"{stem[:110]}.{ext}"
        else:
            name = name[:120]
    return name


def _validate_extension(filename: str) -> str:
    """Return the lower-cased extension or raise HTTP 400."""
    suffix = Path(filename).suffix.lower()
    if suffix not in settings.allowed_extensions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid file extension '{suffix or '(none)'}'. Allowed: .log, .txt",
        )
    return suffix


@router.post(
    "/upload",
    response_model=IncidentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a log file and create an incident",
)
async def upload_log(
    file: UploadFile = File(..., description="A .log or .txt file (max 2 MB)"),
    db: Session = Depends(get_db),
) -> Incident:
    """Accept a log file, parse it heuristically and store an incident.

    Returns the created incident including its unique ``id``.
    The uploaded content is stored as plain text and never executed.
    """
    original_raw = file.filename or ""
    safe_original = sanitize_filename(original_raw)

    # 1) Extension validation (before reading the body)
    suffix = _validate_extension(safe_original)

    # 2) Read body and enforce size / emptiness
    raw: bytes = await file.read()

    if len(raw) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )
    if len(raw) > settings.max_upload_size_bytes:
        raise HTTPException(
            status_code=413,  # Payload Too Large
            detail=f"File exceeds maximum size of {settings.max_upload_size_bytes} bytes (2 MB).",
        )

    # 3) Decode as text. Invalid bytes are replaced — the file is data,
    #    never code to execute. Whitespace-only files count as empty.
    text = raw.decode("utf-8", errors="replace")
    if not text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    # 4) Heuristic parsing (not AI root-cause analysis)
    parsed = parse_log_content(text)

    # 5) Persist the raw log under a safe, unique name
    stored_name = f"{uuid.uuid4().hex}{suffix}"
    upload_dir = settings.upload_path
    upload_dir.mkdir(parents=True, exist_ok=True)
    dest = upload_dir / stored_name
    # Defence in depth: the resolved destination must stay inside uploads/
    if dest.resolve().parent != upload_dir.resolve():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid upload path.",
        )
    dest.write_bytes(raw)

    # 6) Store incident metadata in SQLite
    incident = Incident(
        id=str(uuid.uuid4()),
        filename=safe_original,
        stored_filename=stored_name,
        error_type=parsed.error_type,
        error_message=parsed.error_message,
        traceback=parsed.traceback,
        status="detected",
        severity=parsed.severity,
    )
    db.add(incident)
    db.commit()
    db.refresh(incident)
    event_bus.broadcast_sync(
        "incident.created",
        {"incident_id": incident.id, "error_type": incident.error_type,
         "severity": incident.severity, "status": incident.status,
         "filename": incident.filename},
    )
    return incident


@router.get(
    "",
    response_model=list[IncidentResponse],
    summary="List all incidents (newest first)",
)
def list_incidents(
    search: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    incident_status: str | None = Query(default=None, alias="status"),
    error_type: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[Incident]:
    """Return incidents newest first, with optional dashboard filters."""
    query = db.query(Incident)
    if severity is not None:
        query = query.filter(Incident.severity == severity)
    if incident_status is not None:
        query = query.filter(Incident.status == incident_status)
    if error_type is not None:
        query = query.filter(Incident.error_type == error_type)
    if search:
        needle = f"%{search}%"
        query = query.filter(
            (Incident.error_type.ilike(needle))
            | (Incident.error_message.ilike(needle))
            | (Incident.filename.ilike(needle))
        )
    return query.order_by(Incident.created_at.desc()).all()


@router.get(
    "/{incident_id}",
    response_model=IncidentResponse,
    summary="Retrieve one incident by ID",
)
def get_incident(incident_id: str, db: Session = Depends(get_db)) -> Incident:
    """Return a single incident or 404 when it does not exist."""
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident '{incident_id}' not found.",
        )
    return incident
