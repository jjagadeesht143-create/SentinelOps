"""Pydantic schemas for Phase 2 incident diagnosis.

The Diagnoser Agent produces a :class:`DiagnosisResult`; the API persists it
and returns a :class:`DiagnosisResponse` (result + storage metadata).
No code patches are produced in Phase 2 — diagnosis only.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class EvidenceItem(BaseModel):
    """One piece of evidence behind a diagnosis."""

    kind: str = Field(
        description="log_line | exception | traceback_frame | source_snippet | missing_source | missing_log"
    )
    source: str = Field(description="File or incident field the evidence came from")
    line_number: int | None = None
    snippet: str | None = None
    detail: str = ""


class SourceLocation(BaseModel):
    """Primary file/line location associated with the root cause."""

    file: str
    line: int | None = None
    function: str | None = None


class DiagnosisResult(BaseModel):
    """Schema-validated output of the Diagnoser Agent (pre-persistence)."""

    model_config = ConfigDict(extra="forbid")

    incident_id: str
    error_type: str
    category: str = Field(
        description=(
            "Root-cause category, e.g. undefined_name, missing_dependency, "
            "type_mismatch, invalid_value, missing_attribute, missing_key, "
            "index_out_of_range, division_by_zero, missing_file, syntax_error, "
            "permission_denied, external_failure, runtime_error, unknown"
        )
    )
    root_cause: str = Field(min_length=1)
    explanation: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    severity: str
    status: Literal["completed", "insufficient_evidence"] = "completed"
    primary_location: SourceLocation | None = None
    evidence: list[EvidenceItem] = Field(default_factory=list)
    missing_context: list[str] = Field(default_factory=list)
    suggested_checks: list[str] = Field(
        default_factory=list,
        description="Diagnostic checks for a human to perform. Never code patches (Phase 3).",
    )
    provider: str = "offline"


class DiagnosisResponse(DiagnosisResult):
    """A persisted diagnosis as returned by the API."""

    id: str
    created_at: datetime
