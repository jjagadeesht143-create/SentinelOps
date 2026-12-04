"""Unit tests for the Phase 2 Diagnoser Agent (offline provider)."""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.agents.diagnoser import DiagnoserAgent
from app.agents.providers import OfflineRuleBasedProvider, get_provider
from app.agents.rules import diagnose_with_rules
from app.config import settings
from app.schemas.diagnosis import DiagnosisResult
from app.services.context_retriever import ContextRetriever, DiagnosisContext, extract_frames


def _ctx(error_type="NameError", message="name 'total_price' is not defined",
         traceback=None, frames=None, snippets=None, missing=None, severity="medium"):
    return DiagnosisContext(
        incident_id="inc-1",
        filename="error.log",
        error_type=error_type,
        error_message=message,
        severity=severity,
        traceback=traceback,
        log_text=traceback or f"{error_type}: {message}",
        log_available=True,
        frames=frames or [],
        snippets=snippets or [],
        missing_context=missing or [],
    )


def _incident(**overrides):
    base = dict(
        id="inc-1",
        filename="error.log",
        stored_filename="error.log",
        error_type="NameError",
        error_message="name 'total_price' is not defined",
        severity="medium",
        traceback=(
            "Traceback (most recent call last):\n"
            '  File "app.py", line 25, in <module>\n'
            "    print(total_price)\n"
            "NameError: name 'total_price' is not defined"
        ),
    )
    base.update(overrides)
    return SimpleNamespace(**base)


# --- rules: root-cause categories -------------------------------------------

@pytest.mark.parametrize(
    ("error_type", "message", "category"),
    [
        ("NameError", "name 'x' is not defined", "undefined_name"),
        ("ModuleNotFoundError", "No module named 'numpy'", "missing_dependency"),
        ("ImportError", "No module named requests", "missing_dependency"),
        ("TypeError", "unsupported operand type(s) for +", "type_mismatch"),
        ("ValueError", "invalid literal for int() with base 10: 'abc'", "invalid_value"),
        ("AttributeError", "'NoneType' object has no attribute 'name'", "missing_attribute"),
        ("KeyError", "'user_id'", "missing_key"),
        ("IndexError", "list index out of range", "index_out_of_range"),
        ("ZeroDivisionError", "division by zero", "division_by_zero"),
        ("FileNotFoundError", "[Errno 2] No such file or directory: 'data.csv'", "missing_file"),
        ("SyntaxError", "invalid syntax", "syntax_error"),
        ("PermissionError", "[Errno 13] Permission denied", "permission_denied"),
        ("ConnectionError", "Failed to establish a connection", "external_failure"),
    ],
)
def test_rule_categories(error_type, message, category):
    result = diagnose_with_rules(_ctx(error_type, message))
    assert result.category == category
    assert result.root_cause
    assert result.suggested_checks  # diagnostic checks, never code patches


def test_name_error_extracts_entity():
    result = diagnose_with_rules(_ctx())
    assert result.category == "undefined_name"
    assert result.entity == "total_price"
    assert "total_price" in result.root_cause


# --- provider: confidence, evidence, schema ---------------------------------

def test_confidence_always_within_bounds():
    provider = OfflineRuleBasedProvider()
    for error_type, message in [
        ("NameError", "name 'x' is not defined"),
        ("UnknownError", "INFO boot"),
        ("PaymentError", "card declined"),
        ("SyntaxError", "invalid syntax"),
    ]:
        result = provider.diagnose(_ctx(error_type, message))
        assert 0.0 <= result.confidence <= 1.0


def test_traceback_and_snippet_raise_confidence():
    provider = OfflineRuleBasedProvider()
    tb = "Traceback (most recent call last):\n  File \"app.py\", line 25, in <module>\nNameError: name 'total_price' is not defined"
    frames = extract_frames(tb)
    bare = provider.diagnose(_ctx(traceback=tb))
    with_frames = provider.diagnose(_ctx(traceback=tb, frames=frames))
    assert with_frames.confidence > bare.confidence

    from app.services.context_retriever import SourceSnippet

    snippet = SourceSnippet(
        file="app.py", target_line=25, line_start=24, line_end=26,
        target_text="    print(total_price)", content="x = 1\n    print(total_price)\n",
    )
    with_snippet = provider.diagnose(_ctx(traceback=tb, frames=frames, snippets=[snippet]))
    assert with_snippet.confidence > with_frames.confidence
    assert with_snippet.confidence >= 0.85
    assert any(e.kind == "source_snippet" for e in with_snippet.evidence)


def test_unknown_error_low_confidence_and_insufficient_evidence():
    result = OfflineRuleBasedProvider().diagnose(_ctx("UnknownError", "INFO server started"))
    assert result.category == "unknown"
    assert result.status == "insufficient_evidence"
    assert result.confidence <= 0.2
    assert result.evidence  # exception evidence still attached


def test_custom_error_does_not_crash():
    result = OfflineRuleBasedProvider().diagnose(_ctx("PaymentError", "card declined"))
    assert result.category == "unknown"
    assert "PaymentError" in result.root_cause
    assert 0.0 <= result.confidence <= 1.0


def test_schema_rejects_confidence_out_of_range():
    with pytest.raises(ValidationError):
        DiagnosisResult(
            incident_id="i", error_type="NameError", category="undefined_name",
            root_cause="x", explanation="y", confidence=1.5, severity="low",
        )
    with pytest.raises(ValidationError):
        DiagnosisResult(
            incident_id="i", error_type="NameError", category="undefined_name",
            root_cause="x", explanation="y", confidence=-0.1, severity="low",
        )


def test_result_has_no_code_fix_fields():
    result = OfflineRuleBasedProvider().diagnose(_ctx())
    dumped = result.model_dump()
    assert "patch" not in dumped
    assert "fixed_code" not in dumped
    assert "code_fix" not in dumped


def test_unknown_provider_rejected():
    with pytest.raises(ValueError, match="Unknown diagnoser provider"):
        get_provider("llm")


# --- context retrieval -------------------------------------------------------

def test_extract_frames():
    tb = (
        "Traceback (most recent call last):\n"
        '  File "main.py", line 5, in <module>\n'
        '  File "main.py", line 3, in run\n'
        "ValueError: bad\n"
    )
    frames = extract_frames(tb)
    assert len(frames) == 2
    assert frames[-1].line == 3
    assert frames[-1].function == "run"


def test_missing_stored_log_falls_back_safely(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    (tmp_path / "uploads").mkdir()
    ctx = ContextRetriever().build_context(_incident(stored_filename="gone.log"))
    assert ctx.log_available is False
    assert "NameError" in ctx.log_text  # fell back to incident metadata
    assert any("not found" in note for note in ctx.missing_context)


def test_source_retrieval_finds_file_and_snippet(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    (tmp_path / "uploads").mkdir()
    (tmp_path / "uploads" / "error.log").write_text(_incident().traceback, encoding="utf-8")
    lines = ["# filler"] * 24 + ["    print(total_price)"]
    (tmp_path / "app.py").write_text("\n".join(lines) + "\n", encoding="utf-8")

    ctx = ContextRetriever().build_context(_incident())
    assert ctx.snippets, "expected a source snippet for app.py line 25"
    assert ctx.snippets[0].target_line == 25
    assert "total_price" in ctx.snippets[0].target_text


def test_missing_source_reported_not_raised(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    (tmp_path / "uploads").mkdir()
    (tmp_path / "uploads" / "error.log").write_text(_incident().traceback, encoding="utf-8")

    ctx = ContextRetriever().build_context(_incident())
    assert ctx.snippets == []
    assert any("app.py" in note and "not found" in note for note in ctx.missing_context)


def test_agent_end_to_end_with_stubbed_retrieval():
    class StubRetriever:
        def build_context(self, incident):
            tb = incident.traceback
            return DiagnosisContext(
                incident_id=incident.id, filename=incident.filename,
                error_type=incident.error_type, error_message=incident.error_message,
                severity=incident.severity, traceback=tb, log_text=tb,
                log_available=True, frames=extract_frames(tb),
            )

    result = DiagnoserAgent(retriever=StubRetriever()).diagnose(_incident())
    assert isinstance(result, DiagnosisResult)
    assert result.category == "undefined_name"
    assert result.primary_location is not None
    assert result.primary_location.file == "app.py"
    assert result.primary_location.line == 25
