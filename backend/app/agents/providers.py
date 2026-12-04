"""Diagnosis providers behind a common interface.

Phase 2 ships the deterministic offline provider (no API key, no network).
A future LLM provider implements the same ``diagnose(context)`` protocol
and is selected with ``SENTINELOPS_DIAGNOSER_PROVIDER``; unknown names fail
loudly at construction time rather than silently producing diagnoses.
"""

from __future__ import annotations

from typing import Protocol

from app.agents.rules import diagnose_with_rules
from app.schemas.diagnosis import DiagnosisResult, EvidenceItem, SourceLocation
from app.services.context_retriever import DiagnosisContext


class DiagnosisProvider(Protocol):
    """Interface every diagnosis provider must implement."""

    name: str

    def diagnose(self, context: DiagnosisContext) -> DiagnosisResult: ...


def _confidence(rule, context: DiagnosisContext) -> float:
    """Deterministic evidence-based scoring, clamped to [0, 1]."""
    if rule.category == "unknown":
        # Unknown stays low no matter how much context surrounds it.
        return min(rule.base_confidence, 0.35) if context.error_type != "UnknownError" else 0.12
    score = rule.base_confidence
    if rule.entity:
        score += 0.08
    if context.frames:
        score += 0.07
    if context.snippets:
        score += 0.08
        # Confirmation: the entity appears on the retrieved failing line.
        target = context.snippets[0].target_text
        if rule.entity and rule.entity in target:
            score += 0.05
    return round(min(max(score, 0.0), 0.97), 3)


class OfflineRuleBasedProvider:
    """Deterministic rule-based diagnoser (default, no external calls)."""

    name = "offline"

    def diagnose(self, context: DiagnosisContext) -> DiagnosisResult:
        rule = diagnose_with_rules(context)
        confidence = _confidence(rule, context)

        evidence: list[EvidenceItem] = [
            EvidenceItem(
                kind="exception",
                source=context.filename,
                detail=f"{context.error_type}: {context.error_message}",
            )
        ]
        if context.frames:
            last = context.frames[-1]
            evidence.append(
                EvidenceItem(
                    kind="traceback_frame",
                    source=last.file,
                    line_number=last.line,
                    detail=f"Last traceback frame: {last.file} line {last.line}"
                    + (f" in {last.function}" if last.function else ""),
                )
            )
        for snippet in context.snippets:
            evidence.append(
                EvidenceItem(
                    kind="source_snippet",
                    source=snippet.file,
                    line_number=snippet.target_line,
                    snippet=snippet.content,
                    detail=f"Source around line {snippet.target_line} of {snippet.file}",
                )
            )
        for note in context.missing_context:
            kind = "missing_log" if "log" in note.lower() else "missing_source"
            evidence.append(EvidenceItem(kind=kind, source=context.filename, detail=note))

        explanation = rule.explanation
        if context.snippets:
            s = context.snippets[0]
            explanation += f" Retrieved source at {s.file} line {s.target_line}: `{s.target_text.strip()}`."
        elif context.frames:
            explanation += " The referenced source file was not retrieved, so this diagnosis rests on the log and traceback alone."

        primary = None
        if context.frames:
            last = context.frames[-1]
            display = context.snippets[0].file if context.snippets else last.file
            primary = SourceLocation(file=display, line=last.line, function=last.function)

        return DiagnosisResult(
            incident_id=context.incident_id,
            error_type=context.error_type,
            category=rule.category,
            root_cause=rule.root_cause,
            explanation=explanation,
            confidence=confidence,
            severity=context.severity,
            status="insufficient_evidence" if rule.category == "unknown" else "completed",
            primary_location=primary,
            evidence=evidence,
            missing_context=list(context.missing_context),
            suggested_checks=list(rule.suggested_checks),
            provider=self.name,
        )


def get_provider(name: str) -> DiagnosisProvider:
    """Factory for the configured provider. Raises ValueError if unknown."""
    normalized = (name or "offline").strip().lower()
    if normalized == "offline":
        return OfflineRuleBasedProvider()
    raise ValueError(
        f"Unknown diagnoser provider '{name}'. Available providers: offline. "
        "LLM providers are not configured in Phase 2."
    )
