"""Isolation backends for the Verifier Agent (Phase 4).

Two backends behind one protocol:

- ``ContainerBackend`` — docker/podman with no network and CPU/memory
  limits. Preferred. Unavailable on machines without a container runtime
  (including the current Windows dev machine), in which case selection
  fails closed instead of silently downgrading.
- ``WorkspaceBackend`` — disposable temp-directory copy + subprocess with
  a sanitised environment, allowlisted commands, and timeouts. This is
  workspace isolation only, explicitly NOT an OS sandbox; it runs only
  when an operator selects it and sets the acknowledgement flag.

Commands are never taken from API requests or patch content: the agent
builds them from a fixed server-side allowlist, and each backend only
prepends its own interpreter/launcher.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from app.config import settings
from app.schemas.verification import CommandResult


@dataclass(frozen=True)
class CheckSpec:
    """One allowlisted verification check (arguments after the interpreter)."""

    name: str
    args: list[str]


def _truncate(text: str) -> str:
    limit = settings.verifier_max_output_chars
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [truncated at {limit} chars]"


def _clean_env(workspace: Path) -> dict[str, str]:
    """Minimal environment: no secrets, no API keys, no app settings."""
    env: dict[str, str] = {
        "TEMP": str(workspace),
        "TMP": str(workspace),
        "PYTHONPATH": str(workspace),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "PYTHONIOENCODING": "utf-8",
    }
    # Windows needs SystemRoot for basic process operation; it is not a secret.
    if os.environ.get("SystemRoot"):
        env["SystemRoot"] = os.environ["SystemRoot"]
    return env


def _run_one(argv: list[str], name: str, workspace: Path) -> CommandResult:
    started = time.monotonic()
    try:
        proc = subprocess.run(
            argv,
            cwd=str(workspace),
            env=_clean_env(workspace),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=max(settings.verifier_timeout_seconds, 1),
            shell=False,
        )
        return CommandResult(
            name=name,
            argv=argv,
            exit_code=proc.returncode,
            timed_out=False,
            duration_ms=int((time.monotonic() - started) * 1000),
            stdout=_truncate(proc.stdout or ""),
            stderr=_truncate(proc.stderr or ""),
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return CommandResult(
            name=name,
            argv=argv,
            exit_code=None,
            timed_out=True,
            duration_ms=int((time.monotonic() - started) * 1000),
            stdout=_truncate(stdout),
            stderr=_truncate(stderr),
        )
    except OSError as exc:
        return CommandResult(
            name=name,
            argv=argv,
            exit_code=None,
            timed_out=False,
            duration_ms=int((time.monotonic() - started) * 1000),
            stdout="",
            stderr=f"Failed to start command: {exc}",
        )


class ContainerBackend:
    """Docker/Podman isolation. Preferred when a runtime is available."""

    name = "container"
    level = "container"
    image = "python:3.13-slim"

    def __init__(self) -> None:
        self._exe = shutil.which("docker") or shutil.which("podman")

    def available(self) -> tuple[bool, str]:
        if not self._exe:
            return False, "No container runtime (docker/podman) found on PATH."
        try:
            proc = subprocess.run(
                [self._exe, "info"],
                capture_output=True,
                text=True,
                timeout=10,
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False, "Container runtime did not respond to 'info'."
        if proc.returncode != 0:
            return False, "Container runtime is installed but its daemon is unavailable."
        return True, f"Container runtime available ({self._exe})."

    def run_checks(self, workspace: Path, checks: list[CheckSpec]) -> list[CommandResult]:
        results: list[CommandResult] = []
        for check in checks:
            argv = [
                self._exe or "docker", "run", "--rm",
                "--network", "none",
                "--cpus", "1", "--memory", "512m",
                "-v", f"{workspace}:/work", "-w", "/work",
                self.image, "python", *check.args,
            ]
            results.append(_run_one(argv, check.name, workspace))
        return results


class WorkspaceBackend:
    """Temp-workspace subprocess isolation. NOT an OS sandbox."""

    name = "workspace"
    level = "workspace_only"

    def available(self) -> tuple[bool, str]:
        return True, "Workspace backend (temp copy + subprocess; not an OS sandbox)."

    def run_checks(self, workspace: Path, checks: list[CheckSpec]) -> list[CommandResult]:
        return [
            _run_one([sys.executable, *check.args], check.name, workspace)
            for check in checks
        ]


def select_backend() -> tuple[ContainerBackend | WorkspaceBackend | None, str]:
    """Select the configured backend or return (None, reason) to fail closed."""
    mode = (settings.verifier_backend or "auto").strip().lower()
    if mode in ("auto", "container"):
        backend = ContainerBackend()
        ok, reason = backend.available()
        if ok:
            return backend, reason
        if mode == "container":
            return None, reason
        # auto: fall through to workspace only with explicit acknowledgement
        if settings.allow_workspace_isolation:
            return WorkspaceBackend(), (
                "No container backend available; workspace isolation explicitly "
                "enabled by operator (not an OS sandbox)."
            )
        return None, (
            f"{reason} Workspace isolation is not enabled "
            "(SENTINELOPS_ALLOW_WORKSPACE_ISOLATION=false), so verification "
            "fails closed rather than executing without isolation."
        )
    if mode == "workspace":
        if settings.allow_workspace_isolation:
            return WorkspaceBackend(), "Workspace isolation explicitly enabled by operator (not an OS sandbox)."
        return None, (
            "Workspace backend selected but SENTINELOPS_ALLOW_WORKSPACE_ISOLATION "
            "is false; refusing to execute without the operator acknowledgement."
        )
    return None, f"Unknown verifier backend '{settings.verifier_backend}'."
