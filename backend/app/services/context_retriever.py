"""Context retrieval for the Diagnoser Agent.

Retrieves the two inputs a diagnosis needs:
1. the incident's stored raw log (from ``uploads/``), and
2. source code referenced by the traceback (``File "app.py", line 25``),
   searched under the configured source root.

Everything degrades safely: a missing log file falls back to the incident's
stored metadata, and a missing source file is reported as missing context
instead of raising. Retrieved source is treated as data — never executed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from app.config import settings

_FRAME_RE = re.compile(
    r'File "(?P<file>[^"]+)", line (?P<line>\d+)(?:, in (?P<func>[^\n]+))?'
)

# Directories never searched for source files.
_SKIP_DIRS = {
    ".git", ".hg", ".eden", ".venv", "venv", "__pycache__",
    "node_modules", "uploads", ".pytest_cache", ".mypy_cache",
}


@dataclass(frozen=True)
class TracebackFrame:
    file: str
    line: int
    function: str | None = None


@dataclass(frozen=True)
class SourceSnippet:
    """Source lines around a traceback frame's target line."""

    file: str  # path relative to the source root, POSIX style
    target_line: int
    line_start: int
    line_end: int
    target_text: str
    content: str


@dataclass
class DiagnosisContext:
    """Everything the diagnosis provider reasons over."""

    incident_id: str
    filename: str
    error_type: str
    error_message: str
    severity: str
    traceback: str | None
    log_text: str
    log_available: bool
    frames: list[TracebackFrame] = field(default_factory=list)
    snippets: list[SourceSnippet] = field(default_factory=list)
    missing_context: list[str] = field(default_factory=list)


def extract_frames(traceback: str | None, log_text: str = "") -> list[TracebackFrame]:
    """Extract ``File "...", line N`` frames, preferring the traceback."""
    text = traceback or log_text or ""
    frames: list[TracebackFrame] = []
    for m in _FRAME_RE.finditer(text):
        func = (m.group("func") or "").strip() or None
        frames.append(
            TracebackFrame(file=m.group("file"), line=int(m.group("line")), function=func)
        )
    return frames


class ContextRetriever:
    """Loads log + source context for one incident. Reads settings live."""

    # -- log ---------------------------------------------------------------
    def get_log_text(self, stored_filename: str) -> tuple[str | None, str | None]:
        """Return ``(text, missing_note)`` for a stored upload.

        ``text`` is ``None`` only when the file cannot be found/read, in
        which case ``missing_note`` explains what happened.
        """
        upload_dir = settings.upload_path
        dest = upload_dir / stored_filename
        # Defence in depth: stay inside uploads/ even if the DB were tampered with.
        try:
            if dest.resolve().parent != upload_dir.resolve():
                return None, f"Stored log path for '{stored_filename}' is outside uploads/."
        except OSError:
            return None, f"Stored log file '{stored_filename}' could not be resolved."
        if not dest.is_file():
            return None, f"Stored log file '{stored_filename}' not found in uploads/."
        try:
            return dest.read_text(encoding="utf-8", errors="replace"), None
        except OSError as exc:
            return None, f"Stored log file '{stored_filename}' could not be read ({exc})."

    # -- source ------------------------------------------------------------
    def find_source_file(self, frame_file: str) -> Path | None:
        """Locate a traceback-referenced file under the source root.

        Tries the exact relative path first, then a bounded basename search.
        Returns ``None`` when not found (caller records missing context).
        """
        root = settings.source_path
        if not root.is_dir():
            return None
        # Normalise Windows-style separators from tracebacks.
        rel = frame_file.replace("\\", "/")
        candidate = Path(rel)
        if candidate.is_absolute():
            try:
                resolved = candidate.resolve()
                resolved.relative_to(root.resolve())
            except (OSError, ValueError):
                return None  # absolute path outside the source root: refuse
            return resolved if resolved.is_file() else None

        direct = root / rel
        try:
            # Confine even relative paths: "../secret.py" must not escape root.
            direct.resolve().relative_to(root.resolve())
        except (OSError, ValueError):
            pass  # escapes the root: fall through to the confined basename search
        else:
            if direct.is_file():
                return direct

        basename = candidate.name
        if not basename:
            return None
        matches: list[Path] = []
        for path in root.rglob(basename):
            if any(part in _SKIP_DIRS for part in path.parts):
                continue
            if path.is_file():
                matches.append(path)
            if len(matches) > 20:  # bounded search
                break
        if not matches:
            return None
        matches.sort(key=lambda p: (len(p.parts), p.as_posix()))
        return matches[0]

    def get_snippet(self, path: Path, target_line: int) -> SourceSnippet | None:
        """Return lines around ``target_line`` (1-based), clamped safely."""
        try:
            if path.stat().st_size > settings.max_source_file_bytes:
                return None
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        lines = text.splitlines()
        if not lines:
            return None
        target = min(max(target_line, 1), len(lines))
        ctx = max(settings.diagnosis_context_lines, 0)
        start = max(target - ctx, 1)
        end = min(target + ctx, len(lines))
        root = settings.source_path
        try:
            display = path.resolve().relative_to(root.resolve()).as_posix()
        except (OSError, ValueError):
            display = path.name
        return SourceSnippet(
            file=display,
            target_line=target,
            line_start=start,
            line_end=end,
            target_text=lines[target - 1],
            content="\n".join(lines[start - 1:end]),
        )

    def read_source_lines(self, path: Path) -> list[str] | None:
        """Return all lines of an already-located source file, or None.

        Re-checks confinement to the source root and the size cap, so
        callers (e.g. the Fixer Agent building a diff) can rely on it
        without re-implementing the safety checks. Read-only.
        """
        try:
            path.resolve().relative_to(settings.source_path.resolve())
            if path.stat().st_size > settings.max_source_file_bytes:
                return None
            return path.read_text(encoding="utf-8", errors="replace").splitlines()
        except (OSError, ValueError):
            return None

    # -- combined ----------------------------------------------------------
    def build_context(self, incident) -> DiagnosisContext:
        """Assemble the full context for an incident-like object.

        ``incident`` needs: id, filename, stored_filename, error_type,
        error_message, severity, traceback (the Phase 1 ``Incident`` ORM
        object satisfies this). Never raises for missing files.
        """
        missing: list[str] = []
        log_text, log_note = self.get_log_text(incident.stored_filename)
        log_available = log_text is not None
        if not log_available:
            missing.append(
                log_note or f"Stored log file '{incident.stored_filename}' unavailable."
            )
            # Fall back to what Phase 1 persisted on the incident row.
            parts = [p for p in [incident.traceback, f"{incident.error_type}: {incident.error_message}"] if p]
            log_text = "\n".join(parts)

        frames = extract_frames(incident.traceback, log_text or "")
        snippets: list[SourceSnippet] = []
        seen: set[tuple[str, int]] = set()
        # Most relevant frame first: the last frame is where it raised.
        for frame in reversed(frames):
            key = (frame.file, frame.line)
            if key in seen:
                continue
            seen.add(key)
            path = self.find_source_file(frame.file)
            if path is None:
                note = f"Source file '{frame.file}' (line {frame.line}) not found under source root '{settings.source_path}'."
                if note not in missing:
                    missing.append(note)
                continue
            snippet = self.get_snippet(path, frame.line)
            if snippet is not None:
                snippets.append(snippet)
            if len(snippets) >= 3:  # last frame + up to two callers is enough
                break

        return DiagnosisContext(
            incident_id=incident.id,
            filename=incident.filename,
            error_type=incident.error_type,
            error_message=incident.error_message,
            severity=incident.severity,
            traceback=incident.traceback,
            log_text=log_text or "",
            log_available=log_available,
            frames=frames,
            snippets=snippets,
            missing_context=missing,
        )
