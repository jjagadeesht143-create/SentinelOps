"""Live log monitoring service (Phase 6A).

Polls only explicitly configured files, detects newly appended Python
error entries with the Phase 1 parser, and creates incidents through the
same persistence path as uploads. Log content is data: it is never
executed, imported or evaluated, and monitored files are never modified.

Safety properties:
- Paths come only from server configuration, never from API requests.
- Every configured path must resolve (symlinks included) inside an
  allowed directory; traversal and symlink escapes are rejected.
- Reads are bounded per poll (bytes + lines); a single asyncio task
  polls all sources — no per-file threads are created.
- Rotation (file identity change), truncation (size shrinks), missing
  files and transient read errors are recorded, never fatal.
- Duplicate creation is prevented by a persisted content fingerprint
  (unique in the database) covering source + file identity + offset.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import settings
from app.models.incident import Incident
from app.models.monitoring import MonitoringEvent
from app.services.event_bus import event_bus
from app.services.log_parser import parse_log_content
from app.services.redaction import redact_text


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _source_id_for(path: Path) -> str:
    return hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:16]


def validate_monitor_path(raw: str, allowed_dirs: list[Path]) -> Path:
    """Resolve *raw* and require it to stay inside an allowed directory.

    Raises ValueError for empty values, traversal/symlink escapes and
    paths outside every allowed directory.
    """
    if not raw or not str(raw).strip():
        raise ValueError("Monitored path must not be empty.")
    candidate = Path(str(raw).strip())
    if not candidate.is_absolute():
        candidate = settings.backend_dir / candidate
    resolved = candidate.resolve()
    for allowed in allowed_dirs:
        try:
            resolved.relative_to(allowed.resolve())
            return resolved
        except ValueError:
            continue
    raise ValueError(
        f"Monitored path '{raw}' is outside the allowed monitoring directories."
    )


@dataclass
class MonitoredSource:
    """Runtime state for one configured log file."""

    source_id: str
    path: Path
    label: str
    offset: int = 0
    file_id: tuple[int, int] | None = None
    pending: str = ""
    status: str = "pending"  # pending | ok | missing | error
    last_error: str | None = None
    last_poll_at: datetime | None = None
    incidents_created: int = 0
    events_detected: int = 0
    duplicates_skipped: int = 0

    def to_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "label": self.label,
            "path": str(self.path),
            "status": self.status,
            "last_error": self.last_error,
            "last_poll_at": self.last_poll_at.isoformat() if self.last_poll_at else None,
            "offset": self.offset,
            "incidents_created": self.incidents_created,
            "events_detected": self.events_detected,
            "duplicates_skipped": self.duplicates_skipped,
        }


@dataclass
class PollResult:
    incidents_created: int = 0
    events_detected: int = 0
    duplicates_skipped: int = 0
    errors: list[str] = field(default_factory=list)


class LogMonitor:
    """Single-task poller over the configured sources."""

    def __init__(self) -> None:
        self._sources: list[MonitoredSource] = []
        self._configured_paths: list[str] = []
        self._task: asyncio.Task | None = None
        self._running = False
        self._started_at: datetime | None = None
        self._last_poll_at: datetime | None = None
        self._last_error: str | None = None
        self._total_incidents = 0
        self._total_duplicates = 0
        self.reload_configuration()

    # -- configuration ---------------------------------------------------
    def reload_configuration(
        self, paths: list[str] | None = None, allowed_dirs: list[Path] | None = None
    ) -> list[MonitoredSource]:
        """(Re)load sources from settings (or explicit test configuration)."""
        raw_paths = paths if paths is not None else settings.monitor_source_paths
        if len(raw_paths) > settings.monitor_max_sources:
            raw_paths = raw_paths[: settings.monitor_max_sources]
        allowed = allowed_dirs or settings.monitor_allowed_dir_paths
        previous = {s.source_id: s for s in self._sources}
        sources: list[MonitoredSource] = []
        for raw in raw_paths:
            try:
                resolved = validate_monitor_path(raw, allowed)
            except ValueError:
                continue
            sid = _source_id_for(resolved)
            existing = previous.get(sid)
            if existing is not None:
                sources.append(existing)
            else:
                sources.append(
                    MonitoredSource(source_id=sid, path=resolved, label=resolved.name)
                )
        self._sources = sources
        self._configured_paths = list(raw_paths)
        return sources

    def configure_for_test(self, paths: list[str], allowed_dirs: list[Path]) -> None:
        """Point the monitor at explicit test files (still fully validated)."""
        self.reload_configuration(paths=paths, allowed_dirs=allowed_dirs)

    @property
    def sources(self) -> list[MonitoredSource]:
        return list(self._sources)

    @property
    def is_running(self) -> bool:
        return self._running

    def get_status(self) -> dict:
        return {
            "running": self._running,
            "enabled": settings.monitor_enabled,
            "started_at": self._started_at.isoformat() if self._started_at else None,
            "last_poll_at": self._last_poll_at.isoformat() if self._last_poll_at else None,
            "last_error": self._last_error,
            "poll_interval_seconds": max(0.2, settings.monitor_poll_interval_seconds),
            "source_count": len(self._sources),
            "sources": [s.to_dict() for s in self._sources],
            "total_incidents_created": self._total_incidents,
            "total_duplicates_skipped": self._total_duplicates,
            "websocket_connections": event_bus.connection_count,
        }

    # -- persistence helpers ----------------------------------------------
    def _record(
        self,
        db: Session,
        source: MonitoredSource,
        event_type: str,
        *,
        incident_id: str | None = None,
        fingerprint: str | None = None,
        error_type: str | None = None,
        severity: str | None = None,
        message: str = "",
        detail: str | None = None,
    ) -> MonitoringEvent:
        row = MonitoringEvent(
            id=str(uuid.uuid4()),
            source_id=source.source_id,
            source_label=source.label,
            event_type=event_type,
            incident_id=incident_id,
            dedup_fingerprint=fingerprint,
            error_type=error_type,
            severity=severity,
            message=redact_text(message, max_length=1000),
            detail=redact_text(detail, max_length=1000) if detail else None,
        )
        db.add(row)
        return row

    # -- core detection -----------------------------------------------------
    def process_chunk(
        self,
        db: Session,
        source: MonitoredSource,
        chunk: str,
        *,
        start_offset: int,
        file_id: tuple[int, int] | None,
    ) -> Incident | None:
        """Create at most one incident for *chunk*; None when not an error/duplicate."""
        if not chunk or not chunk.strip():
            return None
        lines = chunk.splitlines()
        if len(lines) > settings.monitor_max_lines_per_poll:
            # Keep the tail: the parser's last-error-wins rule means the
            # newest entries are the relevant ones.
            chunk = "\n".join(lines[-settings.monitor_max_lines_per_poll:])
        parsed = parse_log_content(chunk)
        if parsed.error_type == "UnknownError" and not parsed.traceback:
            return None
        content_hash = hashlib.sha256(chunk.encode("utf-8", errors="replace")).hexdigest()
        fingerprint = hashlib.sha256(
            f"{source.source_id}|{file_id}|{start_offset}|{content_hash}".encode()
        ).hexdigest()
        existing = (
            db.query(MonitoringEvent)
            .filter(MonitoringEvent.dedup_fingerprint == fingerprint)
            .first()
        )
        if existing is not None:
            source.duplicates_skipped += 1
            self._total_duplicates += 1
            self._record(
                db, source, "duplicate_skipped",
                fingerprint=None, error_type=parsed.error_type,
                severity=parsed.severity,
                message=f"Duplicate log event skipped for {source.label}.",
            )
            db.commit()
            event_bus.broadcast_sync(
                "monitoring.duplicate_skipped",
                {"source_id": source.source_id, "label": source.label,
                 "error_type": parsed.error_type},
            )
            return None

        stored_name = f"{uuid.uuid4().hex}.log"
        upload_dir = settings.upload_path
        upload_dir.mkdir(parents=True, exist_ok=True)
        dest = upload_dir / stored_name
        if dest.resolve().parent != upload_dir.resolve():
            raise ValueError("Invalid monitoring storage path.")
        dest.write_text(chunk[: settings.max_upload_size_bytes], encoding="utf-8", errors="replace")

        incident = Incident(
            id=str(uuid.uuid4()),
            filename=source.label,
            stored_filename=stored_name,
            error_type=parsed.error_type,
            error_message=redact_text(parsed.error_message, max_length=1000),
            traceback=redact_text(parsed.traceback, max_length=4000) if parsed.traceback else None,
            status="detected",
            severity=parsed.severity,
        )
        db.add(incident)
        db.flush()
        self._record(
            db, source, "incident_created",
            incident_id=incident.id, fingerprint=fingerprint,
            error_type=parsed.error_type, severity=parsed.severity,
            message=parsed.error_message,
            detail=f"Detected in {source.label} at offset {start_offset}.",
        )
        db.commit()
        db.refresh(incident)
        source.incidents_created += 1
        source.events_detected += 1
        self._total_incidents += 1
        event_bus.broadcast_sync(
            "incident.created",
            {"incident_id": incident.id, "error_type": incident.error_type,
             "severity": incident.severity, "status": incident.status,
             "source_label": source.label},
        )
        event_bus.broadcast_sync(
            "monitoring.event_detected",
            {"source_id": source.source_id, "label": source.label,
             "incident_id": incident.id, "error_type": incident.error_type,
             "severity": incident.severity},
        )
        return incident

    # -- polling ------------------------------------------------------------
    def poll_source(self, db: Session, source: MonitoredSource) -> PollResult:
        result = PollResult()
        source.last_poll_at = _utcnow()
        try:
            stat = source.path.stat()
        except FileNotFoundError:
            if source.status != "missing":
                self._record(db, source, "file_missing",
                             message=f"Monitored file is missing: {source.label}.")
                db.commit()
                event_bus.broadcast_sync(
                    "monitoring.error",
                    {"source_id": source.source_id, "label": source.label,
                     "error": "file_missing"},
                )
            source.status = "missing"
            source.last_error = "Monitored file is missing."
            result.errors.append(source.last_error)
            return result
        except OSError as exc:
            source.status = "error"
            source.last_error = redact_text(str(exc), max_length=500)
            self._record(db, source, "read_error", message=source.last_error)
            db.commit()
            result.errors.append(source.last_error)
            return result

        file_id = (stat.st_dev, stat.st_ino)
        rotated = source.file_id is not None and file_id != source.file_id
        truncated = stat.st_size < source.offset
        if rotated or truncated:
            kind = "rotation_detected" if rotated else "truncation_detected"
            self._record(
                db, source, kind,
                message=f"{kind.replace('_', ' ')} for {source.label}; restarting from beginning.",
            )
            db.commit()
            source.offset = 0
            source.pending = ""
            event_bus.broadcast_sync(
                "monitoring.rotation_detected" if rotated else "monitoring.truncation_detected",
                {"source_id": source.source_id, "label": source.label},
            )
        source.file_id = file_id

        if stat.st_size == source.offset:
            source.status = "ok"
            source.last_error = None
            return result
        if stat.st_size < source.offset:  # defensive; handled above
            source.offset = 0

        try:
            with source.path.open("rb") as handle:
                handle.seek(source.offset)
                raw = handle.read(settings.monitor_max_bytes_per_poll)
        except OSError as exc:
            source.status = "error"
            source.last_error = redact_text(str(exc), max_length=500)
            self._record(db, source, "read_error", message=source.last_error)
            db.commit()
            result.errors.append(source.last_error)
            return result

        if not raw:
            source.status = "ok"
            return result
        text = raw.decode("utf-8", errors="replace")
        combined = source.pending + text
        if combined.endswith("\n") or "\n" not in combined and len(raw) < settings.monitor_max_bytes_per_poll:
            processable, pending = combined, ""
        elif "\n" in combined:
            cut = combined.rfind("\n")
            processable, pending = combined[: cut + 1], combined[cut + 1:]
        else:
            processable, pending = "", combined
        start_offset = source.offset
        source.pending = pending
        # Offset always advances past every byte read; `pending` holds the
        # already-read partial line in memory so it is never re-read.
        source.offset = source.offset + len(raw)
        if processable.strip():
            incident = self.process_chunk(
                db, source, processable, start_offset=start_offset, file_id=file_id
            )
            if incident is not None:
                result.incidents_created += 1
            result.events_detected = source.events_detected
            result.duplicates_skipped = source.duplicates_skipped
        source.status = "ok"
        source.last_error = None
        return result

    def poll_once(self, db: Session) -> PollResult:
        total = PollResult()
        for source in self._sources:
            try:
                part = self.poll_source(db, source)
            except Exception as exc:  # one bad source must not stop the others
                db.rollback()
                msg = redact_text(str(exc), max_length=500)
                source.status = "error"
                source.last_error = msg
                part = PollResult(errors=[msg])
            total.incidents_created += part.incidents_created
            total.duplicates_skipped = sum(s.duplicates_skipped for s in self._sources)
            total.errors.extend(part.errors)
        total.events_detected = sum(s.events_detected for s in self._sources)
        self._last_poll_at = _utcnow()
        return total

    # -- lifecycle ------------------------------------------------------------
    async def _run_loop(self) -> None:
        from app.database import SessionLocal

        while self._running:
            db = SessionLocal()
            try:
                self.poll_once(db)
            except Exception as exc:
                self._last_error = redact_text(str(exc), max_length=500)
                try:
                    db.rollback()
                except Exception:
                    pass
            finally:
                db.close()
            try:
                await asyncio.sleep(max(0.2, settings.monitor_poll_interval_seconds))
            except asyncio.CancelledError:
                break

    async def start(self) -> dict:
        if self._running:
            return self.get_status()
        if not self._sources:
            self.reload_configuration()
        self._running = True
        self._started_at = _utcnow()
        self._last_error = None
        # One task total, regardless of source count.
        self._task = asyncio.create_task(self._run_loop())
        event_bus.broadcast_sync("monitoring.status_changed", {"running": True})
        return self.get_status()

    async def stop(self) -> dict:
        self._running = False
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        event_bus.broadcast_sync("monitoring.status_changed", {"running": False})
        return self.get_status()

    def stop_sync(self) -> dict:
        """Synchronous teardown helper (tests / shutdown without a loop)."""
        self._running = False
        if self._task is not None:
            self._task.cancel()
            self._task = None
        return self.get_status()


# Single shared monitor — deliberately one poller per process.
log_monitor = LogMonitor()
