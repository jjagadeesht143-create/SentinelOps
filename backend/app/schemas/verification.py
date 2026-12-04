"""Pydantic schemas for Phase 4 patch verification reports.

A ``passed`` report means: the patch applied cleanly inside the isolated
workspace AND every required allowlisted check passed there. It never
means the production source was changed — originals are never touched.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

VerificationStatus = Literal["pending", "running", "passed", "failed", "inconclusive"]


class CommandResult(BaseModel):
    """Captured result of one allowlisted verification command."""

    name: str
    argv: list[str]
    exit_code: int | None = None  # None when timed out / not started
    timed_out: bool = False
    duration_ms: int = 0
    stdout: str = ""
    stderr: str = ""


class VerificationResult(BaseModel):
    """Schema-validated output of the Verifier Agent (pre-persistence)."""

    model_config = ConfigDict(extra="forbid")

    patch_id: str
    incident_id: str
    status: VerificationStatus
    stage: str = Field(
        description="validation | isolation | apply | checks | complete"
    )
    isolation_backend: str = "none"
    isolation_level: str = Field(
        default="none",
        description="container | workspace_only | none — workspace_only is NOT an OS sandbox",
    )
    patch_applied: bool = False
    summary: str = ""
    error: str | None = None
    notes: list[str] = Field(default_factory=list)
    commands: list[CommandResult] = Field(default_factory=list)
    duration_ms: int = 0


class VerificationResponse(VerificationResult):
    """A persisted verification report as returned by the API."""

    id: str
    created_at: datetime
