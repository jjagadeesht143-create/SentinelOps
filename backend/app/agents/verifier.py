"""Verifier Agent (Phase 4).

Verifies one Phase 3 patch proposal inside a disposable workspace:

validate diff → select isolation backend → copy target (+ project tests)
→ apply patch to the copy only → run allowlisted checks → report.

Original project files are never modified, patches never run in the
original project, and any failure to guarantee isolation fails closed
with ``inconclusive`` instead of executing unsafely. A ``passed`` report
means the patch applied in the workspace and every required check passed
there — nothing more.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path

from app.agents.verification_backends import CheckSpec, select_backend
from app.schemas.verification import VerificationResult
from app.services.context_retriever import ContextRetriever
from app.services.patch_applier import (
    PatchApplyError,
    PatchValidationError,
    apply_patch,
    parse_unified_diff,
)

_COPY_CONFIGS = ("pytest.ini", "pyproject.toml", "setup.cfg")
_MAX_TEST_FILES = 50


class VerifierAgent:
    """Modular verifier with injectable retriever/backend selector."""

    def __init__(self, retriever: ContextRetriever | None = None, backend_selector=None) -> None:
        self._retriever = retriever or ContextRetriever()
        self._select_backend = backend_selector or select_backend

    # -- workspace preparation ----------------------------------------------
    def _prepare_workspace(self, root: Path, target_rel: str, source_path: Path) -> tuple[Path, list[str]]:
        """Create the temp workspace and copy only the necessary files."""
        workspace = Path(tempfile.mkdtemp(prefix="sentinelops-verify-"))
        notes: list[str] = []
        dest = workspace / target_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_path, dest)

        tests_dir = root / "tests"
        if tests_dir.is_dir():
            copied = 0
            for path in sorted(tests_dir.rglob("*.py")):
                if copied >= _MAX_TEST_FILES:
                    notes.append(f"Project tests truncated at {_MAX_TEST_FILES} files.")
                    break
                if path.is_symlink():
                    notes.append(f"Skipped symlinked test file '{path.name}'.")
                    continue
                try:
                    if path.stat().st_size > 1_000_000:
                        continue
                    rel = path.relative_to(root)
                except (OSError, ValueError):
                    continue
                target = workspace / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
                copied += 1
            if copied:
                notes.append(f"Copied {copied} project test file(s) into the workspace.")
        for name in _COPY_CONFIGS:
            cfg = root / name
            if cfg.is_file() and not cfg.is_symlink() and cfg.stat().st_size <= 100_000:
                shutil.copyfile(cfg, workspace / name)
        return workspace, notes

    # -- main flow ------------------------------------------------------------
    def verify(self, patch, incident) -> VerificationResult:
        started = time.monotonic()
        base = dict(patch_id=patch.id, incident_id=patch.incident_id)
        notes: list[str] = []

        def _done(**kw) -> VerificationResult:
            kw.setdefault("duration_ms", int((time.monotonic() - started) * 1000))
            kw.setdefault("notes", notes)
            result = VerificationResult(**base, **kw)
            return VerificationResult.model_validate(result.model_dump())

        # 1) Validation: a verifiable proposal must carry a scoped diff.
        if not patch.diff_available or not patch.proposed_diff:
            return _done(
                status="inconclusive", stage="validation",
                summary="Proposal has no unified diff to verify (suggestion-only proposal).",
                error="no_diff",
            )
        if not patch.affected_file:
            return _done(
                status="inconclusive", stage="validation",
                summary="Proposal does not establish an affected file, so there is no safe target to verify.",
                error="no_affected_file",
            )
        try:
            parsed = parse_unified_diff(patch.proposed_diff, expected_target=patch.affected_file)
        except PatchValidationError as exc:
            return _done(
                status="failed", stage="validation",
                summary=f"Patch format/scope validation failed: {exc}",
                error=str(exc),
            )

        # 2) Isolation: fail closed when no acceptable backend is usable.
        backend, reason = self._select_backend()
        if backend is None:
            return _done(
                status="inconclusive", stage="isolation", isolation_backend="none",
                summary="Safe isolation could not be guaranteed; nothing was executed.",
                error=reason,
            )
        notes.append(reason)

        # 3) Locate + confine the original target (read-only).
        from app.config import settings

        source_path = self._retriever.find_source_file(patch.affected_file)
        if source_path is None:
            return _done(
                status="inconclusive", stage="isolation",
                isolation_backend=backend.name, isolation_level=backend.level,
                summary=f"Target source '{patch.affected_file}' was not found under the configured source root.",
                error="target_not_found",
            )
        try:
            source_path.resolve().relative_to(settings.source_path.resolve())
        except (OSError, ValueError):
            return _done(
                status="failed", stage="validation",
                isolation_backend=backend.name, isolation_level=backend.level,
                summary=f"Target source '{patch.affected_file}' resolves outside the source root.",
                error="target_outside_root",
            )

        workspace: Path | None = None
        try:
            workspace, copy_notes = self._prepare_workspace(
                settings.source_path, parsed.target_path, source_path
            )
            notes.extend(copy_notes)

            # 4) Apply the patch to the workspace copy only.
            copied = workspace / parsed.target_path
            original_lines = copied.read_text(encoding="utf-8", errors="replace").splitlines()
            try:
                patched_lines = apply_patch(original_lines, parsed)
            except PatchApplyError as exc:
                return _done(
                    status="failed", stage="apply",
                    isolation_backend=backend.name, isolation_level=backend.level,
                    summary=f"Patch did not apply cleanly in the workspace: {exc}",
                    error=str(exc),
                )
            copied.write_text("\n".join(patched_lines) + "\n", encoding="utf-8")

            # 5) Allowlisted checks in the isolated workspace.
            checks = [CheckSpec("syntax_check", ["-m", "py_compile", parsed.target_path])]
            if (workspace / "tests").is_dir():
                checks.append(
                    CheckSpec("project_tests", ["-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"])
                )
            else:
                notes.append("No project tests/ directory copied; only the syntax check was required.")
            commands = backend.run_checks(workspace, checks)

            failed = [c for c in commands if c.timed_out or c.exit_code != 0]
            if failed:
                names = ", ".join(c.name for c in failed)
                return _done(
                    status="failed", stage="checks", patch_applied=True,
                    isolation_backend=backend.name, isolation_level=backend.level,
                    summary=f"Patch applied in the workspace, but check(s) failed: {names}.",
                    error=f"check_failed:{names}",
                    commands=commands,
                )
            return _done(
                status="passed", stage="complete", patch_applied=True,
                isolation_backend=backend.name, isolation_level=backend.level,
                summary=(
                    "Patch applied cleanly in the isolated workspace and all required "
                    "checks passed there. Original project files were not modified; "
                    "this is not production verification."
                ),
                commands=commands,
            )
        except Exception as exc:  # fail closed on any unexpected error
            return _done(
                status="inconclusive", stage="isolation",
                isolation_backend=getattr(backend, "name", "none"),
                isolation_level=getattr(backend, "level", "none"),
                summary="Verification could not be completed safely; nothing was executed in the original project.",
                error=f"{type(exc).__name__}: {exc}",
            )
        finally:
            if workspace is not None:
                shutil.rmtree(workspace, ignore_errors=True)
                notes.append("Temporary verification workspace removed.")
