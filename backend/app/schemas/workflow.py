"""Pydantic schemas for Phase 5 Supervisor workflows.

Clients can never supply a workflow status, stage, or agent result: the
request schemas contain only a human decision (reviewer + comment), and
every state is computed and validated server-side.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.diagnosis import DiagnosisResponse
from app.schemas.incident import IncidentResponse
from app.schemas.patch import PatchProposalResponse
from app.schemas.verification import VerificationResponse

WorkflowStatus = Literal[
    "pending",
    "diagnosing",
    "diagnosed",
    "generating_patch",
    "patch_generated",
    "verifying",
    "verified",
    "verification_failed",
    "awaiting_approval",
    "approved",
    "rejected",
    "failed",
    "cancelled",
]

ExecutionStatus = Literal[
    "pending", "running", "succeeded", "failed", "inconclusive", "skipped"
]


class ApprovalRequest(BaseModel):
    """A human decision. No status/result fields are accepted."""

    model_config = ConfigDict(extra="forbid")

    reviewer: str = Field(min_length=1, max_length=255)
    comment: str | None = Field(default=None, max_length=2000)

    @field_validator("reviewer")
    @classmethod
    def _reviewer_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("reviewer must not be blank")
        return value


class AgentExecutionResponse(BaseModel):
    id: str
    workflow_id: str
    agent_name: str
    stage: str
    status: ExecutionStatus
    attempt: int
    result_id: str | None = None
    error: str | None = None
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: int = 0


class WorkflowTransitionResponse(BaseModel):
    id: str
    workflow_id: str
    from_status: str | None = None
    to_status: WorkflowStatus
    stage: str
    actor: str
    detail: str | None = None
    created_at: datetime


class ApprovalResponse(BaseModel):
    id: str
    workflow_id: str
    patch_id: str
    verification_id: str
    decision: Literal["approved", "rejected"]
    reviewer: str
    comment: str | None = None
    created_at: datetime


class WorkflowResponse(BaseModel):
    id: str
    incident_id: str
    diagnosis_id: str | None = None
    patch_id: str | None = None
    verification_id: str | None = None
    status: WorkflowStatus
    stage: str
    error: str | None = None
    retry_count: int = 0
    started_at: datetime
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class WorkflowDetailResponse(WorkflowResponse):
    approval: ApprovalResponse | None = None
    executions: list[AgentExecutionResponse] = Field(default_factory=list)


class WorkflowHistoryResponse(BaseModel):
    workflow_id: str
    status: WorkflowStatus
    transitions: list[WorkflowTransitionResponse] = Field(default_factory=list)
    executions: list[AgentExecutionResponse] = Field(default_factory=list)


class WorkflowReportResponse(BaseModel):
    """Final incident response report, assembled from persisted records."""

    workflow: WorkflowDetailResponse
    incident: IncidentResponse | None = None
    diagnosis: DiagnosisResponse | None = None
    patch: PatchProposalResponse | None = None
    verification: VerificationResponse | None = None
    approval: ApprovalResponse | None = None
    outcome: str
    production_patch_applied: bool = False
    deployed: bool = False
    generated_at: datetime
