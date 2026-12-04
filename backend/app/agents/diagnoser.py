"""Diagnoser Agent (Phase 2).

Orchestrates one diagnosis:
1. retrieve the incident's log + referenced source code
   (:class:`~app.services.context_retriever.ContextRetriever`),
2. run the configured diagnosis provider over that context,
3. return a schema-validated :class:`DiagnosisResult`.

The agent never generates or applies code fixes (that is Phase 3), never
executes retrieved code/logs, and never raises for missing files — missing
context is reported inside the result.
"""

from __future__ import annotations

from app.agents.providers import DiagnosisProvider, get_provider
from app.config import settings
from app.schemas.diagnosis import DiagnosisResult
from app.services.context_retriever import ContextRetriever


class DiagnoserAgent:
    """Modular diagnoser with pluggable provider and retriever."""

    def __init__(
        self,
        provider: DiagnosisProvider | None = None,
        retriever: ContextRetriever | None = None,
    ) -> None:
        self._provider = provider
        self._retriever = retriever or ContextRetriever()

    @property
    def provider(self) -> DiagnosisProvider:
        if self._provider is None:
            self._provider = get_provider(settings.diagnoser_provider)
        return self._provider

    def diagnose(self, incident) -> DiagnosisResult:
        """Diagnose one incident-like object and return a validated result.

        ``incident`` is the Phase 1 ``Incident`` ORM object (id, filename,
        stored_filename, error_type, error_message, severity, traceback).
        """
        context = self._retriever.build_context(incident)
        result = self.provider.diagnose(context)
        # Schema validation is explicit: providers must return valid output.
        return DiagnosisResult.model_validate(result.model_dump())
