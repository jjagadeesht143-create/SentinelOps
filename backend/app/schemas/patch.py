"""Pydantic schemas for Phase 3 patch proposals.

A patch proposal is a *suggestion for human review*. It is never applied,
never executed, and never described as verified. When no reliable unified
diff can be produced, ``proposed_diff`` is ``None`` and the proposal relies
on the clearly labelled ``suggested_fix`` text instead.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PatchProposalResult(BaseModel):
    """Schema-validated output of the Fixer Agent (pre-persistence)."""

    model_config = ConfigDict(extra="forbid")

    incident_id: str
    diagnosis_id: str
    affected_file: str | None = Field(
        default=None,
        description="Source-root-relative path, only when reliably identified from retrieved source",
    )
    affected_line: int | None = None
    problem_description: str = Field(min_length=1)
    root_cause_explanation: str = Field(min_length=1)
    proposed_diff: str | None = Field(
        default=None,
        description="Unified diff when a reliable mechanical fix exists; otherwise None (never fabricated)",
    )
    diff_available: bool = False
    suggested_fix: str = Field(
        min_length=1,
        description="Human-readable suggested fix. A proposal only — not applied code.",
    )
    change_explanation: str = Field(min_length=1)
    suggested_tests: list[str] = Field(
        default_factory=list,
        description="Suggested verification steps for a human to run later. None are executed in Phase 3.",
    )
    status: Literal["pending_review"] = "pending_review"
    application_status: Literal["not_applied"] = "not_applied"
    verification_status: Literal["not_verified"] = "not_verified"
    provider: str = "offline"


class PatchProposalResponse(PatchProposalResult):
    """A persisted patch proposal as returned by the API."""

    id: str
    created_at: datetime
