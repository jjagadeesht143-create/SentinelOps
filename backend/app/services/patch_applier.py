"""Strict unified-diff parsing and in-memory application (Phase 4).

Patch content is untrusted. The parser accepts exactly one target file,
relative paths only, and well-formed hunks; the applier verifies every
context/removal line against the copied file before producing new content.
Nothing here touches the filesystem — callers work on workspace copies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


class PatchValidationError(ValueError):
    """The diff is malformed or targets something out of scope."""


class PatchApplyError(ValueError):
    """The diff does not apply cleanly to the target content."""


_HUNK_RE = re.compile(
    r"^@@ -(?P<old_start>\d+)(?:,(?P<old_count>\d+))? "
    r"\+(?P<new_start>\d+)(?:,(?P<new_count>\d+))? @@"
)


@dataclass
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: list[tuple[str, str]] = field(default_factory=list)  # (kind, text)


@dataclass
class ParsedPatch:
    target_path: str  # POSIX-style, relative to the source root
    hunks: list[Hunk]


def _clean_header_path(raw: str) -> str:
    path = raw.strip().split("\t")[0].strip()
    for prefix in ("a/", "b/"):
        if path.startswith(prefix):
            path = path[len(prefix):]
            break
    return path


def validate_target_path(path: str, expected: str | None) -> str:
    """Validate a diff target path; return it normalised or raise."""
    if not path:
        raise PatchValidationError("Patch has an empty target path.")
    if path == "/dev/null":
        raise PatchValidationError("Patch creates or deletes files (/dev/null), which is out of scope.")
    if "\\" in path:
        raise PatchValidationError(f"Patch target '{path}' must use forward slashes.")
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        raise PatchValidationError(f"Patch target '{path}' is an absolute path.")
    parts = path.split("/")
    if any(part in ("..", "") for part in parts):
        raise PatchValidationError(f"Patch target '{path}' contains traversal or empty components.")
    if expected is not None and path != expected.replace("\\", "/"):
        raise PatchValidationError(
            f"Patch target '{path}' does not match the proposal's affected file '{expected}'."
        )
    return path


def parse_unified_diff(text: str, expected_target: str | None = None) -> ParsedPatch:
    """Parse *text* as a single-file unified diff or raise."""
    if not text or not text.strip():
        raise PatchValidationError("Patch content is empty.")
    lines = text.splitlines()
    target: str | None = None
    hunks: list[Hunk] = []
    current: Hunk | None = None
    saw_old_header = False

    def _close_hunk() -> None:
        if current is None:
            return
        old_seen = sum(1 for k, _ in current.lines if k in (" ", "-"))
        new_seen = sum(1 for k, _ in current.lines if k in (" ", "+"))
        if old_seen != current.old_count or new_seen != current.new_count:
            raise PatchValidationError(
                f"Hunk @@ -{current.old_start},{current.old_count} +{current.new_start},{current.new_count} @@ "
                f"declares counts that do not match its body ({old_seen}/{new_seen})."
            )
        if not any(k in ("-", "+") for k, _ in current.lines):
            raise PatchValidationError("Hunk contains no changes.")

    for line in lines:
        if line.startswith("--- "):
            if hunks or current is not None:
                raise PatchValidationError("Multiple file patches are out of scope.")
            if _clean_header_path(line[4:]) == "/dev/null":
                raise PatchValidationError(
                    "Patch creates a new file (/dev/null source), which is out of scope."
                )
            saw_old_header = True
            continue
        if line.startswith("+++ "):
            if not saw_old_header:
                raise PatchValidationError("Missing '---' header before '+++'.")
            target = validate_target_path(_clean_header_path(line[4:]), expected_target)
            continue
        m = _HUNK_RE.match(line)
        if m:
            if target is None:
                raise PatchValidationError("Hunk appears before the file headers.")
            _close_hunk()
            if int(m.group("old_start")) == 0:
                raise PatchValidationError("Patch hunks starting at line 0 (file creation) are out of scope.")
            current = Hunk(
                old_start=int(m.group("old_start")),
                old_count=int(m.group("old_count") or "1"),
                new_start=int(m.group("new_start")),
                new_count=int(m.group("new_count") or "1"),
            )
            hunks.append(current)
            continue
        if current is None:
            if line.strip() == "":
                continue
            raise PatchValidationError(f"Unexpected line outside a hunk: {line[:60]!r}")
        if line.startswith("\\"):
            continue  # "\ No newline at end of file" marker
        kind = line[:1]
        if kind not in (" ", "-", "+"):
            raise PatchValidationError(f"Invalid hunk line: {line[:60]!r}")
        current.lines.append((kind, line[1:]))

    _close_hunk()
    if target is None:
        raise PatchValidationError("Patch has no '+++' target header.")
    if not hunks:
        raise PatchValidationError("Patch has no hunks.")
    return ParsedPatch(target_path=target, hunks=hunks)


def apply_patch(original_lines: list[str], patch: ParsedPatch) -> list[str]:
    """Apply *patch* to *original_lines* (no trailing newlines) or raise."""
    result: list[str] = []
    cursor = 0  # index into original_lines
    for hunk in patch.hunks:
        start_idx = hunk.old_start - 1
        if start_idx < cursor:
            raise PatchApplyError("Hunks overlap or are out of order.")
        # Copy untouched lines before this hunk.
        result.extend(original_lines[cursor:start_idx])
        cursor = start_idx
        for kind, text in hunk.lines:
            if kind == " ":
                if cursor >= len(original_lines) or original_lines[cursor] != text:
                    raise PatchApplyError(
                        f"Context mismatch at line {cursor + 1}: expected {text!r}."
                    )
                result.append(original_lines[cursor])
                cursor += 1
            elif kind == "-":
                if cursor >= len(original_lines) or original_lines[cursor] != text:
                    raise PatchApplyError(
                        f"Removed line mismatch at line {cursor + 1}: expected {text!r}."
                    )
                cursor += 1
            else:  # "+"
                result.append(text)
    result.extend(original_lines[cursor:])
    return result
