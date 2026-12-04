"""Fixer Agent (Phase 3).

Given an incident and its persisted Phase 2 diagnosis, proposes a minimal
fix for human review:

1. retrieve the diagnosed source location via the Phase 2
   :class:`~app.services.context_retriever.ContextRetriever`
   (source-root-confined, read-only),
2. build a proposal with the configured fix provider,
3. return a schema-validated :class:`PatchProposalResult`.

Hard safety rules: the agent never writes, edits, or deletes source files,
never applies or executes patches, and never executes retrieved code. A
diff exists only when the failing line was retrieved and a mechanical fix
is reliable; otherwise the proposal is a labelled suggestion with no diff.
Human approval (a later phase) remains mandatory before any application.
"""

from __future__ import annotations

from typing import Protocol

from app.agents.fix_rules import build_fix
from app.config import settings
from app.schemas.patch import PatchProposalResult
from app.services.context_retriever import ContextRetriever


class FixProvider(Protocol):
    """Interface every fix provider must implement."""

    name: str

    def propose(self, *, incident, diagnosis, snippet, source_lines) -> PatchProposalResult: ...


class OfflineFixProvider:
    """Deterministic proposal builder (default, no external calls)."""

    name = "offline"

    def propose(self, *, incident, diagnosis, snippet, source_lines) -> PatchProposalResult:
        draft = build_fix(diagnosis=diagnosis, snippet=snippet, source_lines=source_lines)
        root_explanation = diagnosis.root_cause
        if getattr(diagnosis, "explanation", None):
            root_explanation = f"{diagnosis.root_cause} {diagnosis.explanation}"
        return PatchProposalResult(
            incident_id=incident.id,
            diagnosis_id=diagnosis.id,
            affected_file=draft.affected_file,
            affected_line=draft.affected_line,
            problem_description=draft.problem_description,
            root_cause_explanation=root_explanation,
            proposed_diff=draft.proposed_diff,
            diff_available=draft.diff_available,
            suggested_fix=draft.suggested_fix,
            change_explanation=draft.change_explanation,
            suggested_tests=draft.suggested_tests,
            status="pending_review",
            application_status="not_applied",
            verification_status="not_verified",
            provider=self.name,
        )


def get_fix_provider(name: str) -> FixProvider:
    """Factory for the configured fix provider. Raises ValueError if unknown."""
    normalized = (name or "offline").strip().lower()
    if normalized == "offline":
        return OfflineFixProvider()
    raise ValueError(
        f"Unknown fixer provider '{name}'. Available providers: offline."
    )


class FixerAgent:
    """Modular fixer with pluggable provider and retriever (Phase 2 reuse)."""

    def __init__(
        self,
        provider: FixProvider | None = None,
        retriever: ContextRetriever | None = None,
    ) -> None:
        self._provider = provider
        self._retriever = retriever or ContextRetriever()

    @property
    def provider(self) -> FixProvider:
        if self._provider is None:
            self._provider = get_fix_provider(settings.fixer_provider)
        return self._provider

    def propose(self, incident, diagnosis) -> PatchProposalResult:
        """Propose a fix for *incident* from its persisted *diagnosis*.

        ``diagnosis`` is the Phase 2 ``Diagnosis`` ORM object. Source is
        retrieved read-only; unlocatable source yields a suggestion-only
        proposal (no fabricated file, line content, or diff).
        """
        snippet = None
        source_lines = None
        affected_file = getattr(diagnosis, "affected_file", None)
        affected_line = getattr(diagnosis, "affected_line", None)
        if affected_file and affected_line:
            path = self._retriever.find_source_file(affected_file)
            if path is not None:
                snippet = self._retriever.get_snippet(path, affected_line)
                if snippet is not None:
                    source_lines = self._retriever.read_source_lines(path)

        result = self.provider.propose(
            incident=incident,
            diagnosis=diagnosis,
            snippet=snippet,
            source_lines=source_lines,
        )
        return PatchProposalResult.model_validate(result.model_dump())
