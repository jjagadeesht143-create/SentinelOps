"""Application configuration via pydantic-settings.

All settings can be overridden through environment variables prefixed with
``SENTINELOPS_`` or through a ``.env`` file in the backend directory.
No secrets are hardcoded here.
"""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ directory (parent of app/)
BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Central application settings."""

    model_config = SettingsConfigDict(
        env_prefix="SENTINELOPS_",
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "SentinelOps"
    app_version: str = "0.1.0"
    debug: bool = False

    host: str = "127.0.0.1"
    port: int = 8000

    # SQLite by default; path is resolved relative to backend/
    database_url: str = "sqlite:///./sentinelops.db"

    # Access protection (Option B): GET endpoints stay public, while every
    # state-changing request (POST/PUT/PATCH/DELETE) must send this key in
    # the X-API-Key header. Sourced only from SENTINELOPS_API_KEY; never
    # hardcoded. When unset/blank the guard fails closed with 503 (see
    # app/main.py) rather than allowing unauthenticated actions.
    api_key: str | None = None

    # Upload handling
    upload_dir: str = "uploads"
    max_upload_size_bytes: int = 2 * 1024 * 1024  # 2 MB
    allowed_extensions: set[str] = {".log", ".txt"}

    # Phase 2 — Diagnoser Agent
    # "offline" is the deterministic rule-based provider (no API key needed).
    # Future LLM providers plug in behind the same interface via this setting.
    diagnoser_provider: str = "offline"
    # Root searched for source files referenced by tracebacks (e.g. app.py).
    # Relative paths resolve against backend/; when unset, the repository
    # root (parent of backend/) is searched. Missing files degrade safely
    # to log-only diagnosis.
    source_root: str | None = None
    diagnosis_context_lines: int = 4
    max_source_file_bytes: int = 1_000_000

    # Phase 3 — Fixer Agent (proposals only; never applies patches)
    fixer_provider: str = "offline"

    # Phase 4 — Verifier Agent (isolated verification only; never touches
    # original sources). "auto" prefers a container backend (docker/podman)
    # and fails closed (inconclusive) when no isolation backend is usable.
    # The workspace backend is NOT an OS sandbox: it only runs when
    # explicitly selected AND allow_workspace_isolation is true.
    verifier_backend: str = "auto"  # auto | container | workspace
    allow_workspace_isolation: bool = False
    verifier_timeout_seconds: int = 30
    verifier_max_output_chars: int = 20_000

    # Phase 5 — Supervisor Agent (orchestration + human approval gate).
    # Approval records a decision only; it never applies or deploys.
    supervisor_max_retries: int = 3

    # Phase 6 — Live log monitoring (explicitly configured files only).
    # Disabled by default; enabling never scans the filesystem — only the
    # exact files listed in monitor_log_paths are ever opened, and each
    # must resolve inside one of monitor_allowed_dirs.
    monitor_enabled: bool = False
    monitor_log_paths: str = ""
    monitor_allowed_dirs: str = ""
    monitor_poll_interval_seconds: float = 1.0
    monitor_max_bytes_per_poll: int = 256 * 1024
    monitor_max_lines_per_poll: int = 1000
    monitor_max_sources: int = 20

    # CORS — React dev servers (Vite 5173, CRA 3000) plus local FastAPI docs
    cors_origins: list[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    @property
    def upload_path(self) -> Path:
        """Absolute path to the uploads directory."""
        path = Path(self.upload_dir)
        if not path.is_absolute():
            path = BACKEND_DIR / path
        return path

    @property
    def source_path(self) -> Path:
        """Absolute path of the source root searched by the Diagnoser."""
        if self.source_root:
            path = Path(self.source_root)
            if not path.is_absolute():
                path = BACKEND_DIR / path
            return path
        # Default: repository root (parent of backend/)
        return BACKEND_DIR.parent

    @property
    def backend_dir(self) -> Path:
        return BACKEND_DIR

    @property
    def monitor_source_paths(self) -> list[str]:
        """Explicitly configured log files (comma-separated setting)."""
        return [p.strip() for p in self.monitor_log_paths.split(",") if p.strip()]

    @property
    def monitor_allowed_dir_paths(self) -> list[Path]:
        """Directories monitored files must resolve inside.

        When unset, only the repository root and the backend directory are
        allowed — never the whole filesystem.
        """
        raw = [p.strip() for p in self.monitor_allowed_dirs.split(",") if p.strip()]
        if not raw:
            return [BACKEND_DIR.parent.resolve(), BACKEND_DIR.resolve()]
        resolved: list[Path] = []
        for item in raw:
            path = Path(item)
            if not path.is_absolute():
                path = BACKEND_DIR / path
            resolved.append(path.resolve())
        return resolved


settings = Settings()
