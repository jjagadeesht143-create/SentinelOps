"""Unit tests for the Phase 3 Fixer Agent (offline provider)."""

import hashlib
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.agents.fixer import FixerAgent, get_fix_provider
from app.config import settings
from app.schemas.patch import PatchProposalResult
from app.services.context_retriever import ContextRetriever


def _incident(**overrides):
    base = dict(id="inc-1", filename="error.log")
    base.update(overrides)
    return SimpleNamespace(**base)


def _diagnosis(**overrides):
    base = dict(
        id="diag-1",
        category="undefined_name",
        error_type="NameError",
        root_cause="The name 'total_price' was referenced before any value was assigned to it.",
        explanation="Python raised NameError at app.py line 10.",
        affected_file="app.py",
        affected_line=10,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _hash(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_missing_colon_generates_real_diff_and_leaves_source_unchanged(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    src = tmp_path / "broken.py"
    src.write_text("x = 1\nif x\n    print(x)\n", encoding="utf-8")
    before = _hash(src)

    diagnosis = _diagnosis(
        category="syntax_error", error_type="SyntaxError",
        root_cause="The Python parser could not parse the source: invalid syntax",
        affected_file="broken.py", affected_line=2,
    )
    result = FixerAgent().propose(_incident(), diagnosis)

    assert result.diff_available is True
    assert result.proposed_diff is not None
    assert "--- a/broken.py" in result.proposed_diff
    assert "+if x:" in result.proposed_diff
    assert result.affected_file == "broken.py"
    assert result.status == "pending_review"
    assert result.application_status == "not_applied"
    assert result.verification_status == "not_verified"
    assert _hash(src) == before  # source file untouched


def test_ambiguous_syntax_header_gets_no_diff(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    src = tmp_path / "bad.py"
    src.write_text("def broken(:\n    pass\n", encoding="utf-8")
    diagnosis = _diagnosis(
        category="syntax_error", error_type="SyntaxError",
        root_cause="The Python parser could not parse the source: invalid syntax",
        affected_file="bad.py", affected_line=1,
    )
    result = FixerAgent().propose(_incident(), diagnosis)
    assert result.diff_available is False
    assert result.proposed_diff is None
    assert "no reliable diff" in result.suggested_fix.lower()


def test_undefined_name_suggestion_without_invented_code(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    src = tmp_path / "app.py"
    lines = [f"# line {i}" for i in range(1, 10)] + ["    print(total_price)"]
    src.write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = FixerAgent().propose(_incident(), _diagnosis())
    assert result.diff_available is False
    assert result.proposed_diff is None
    assert "total_price" in result.suggested_fix
    assert "does not invent" in result.suggested_fix
    assert result.affected_file == "app.py"


def test_missing_dependency_is_environment_suggestion(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    diagnosis = _diagnosis(
        category="missing_dependency", error_type="ModuleNotFoundError",
        root_cause="The module 'numpy' could not be imported because it is not available in this Python environment.",
        affected_file=None, affected_line=None,
    )
    result = FixerAgent().propose(_incident(), diagnosis)
    assert result.proposed_diff is None
    assert "numpy" in result.suggested_fix
    assert "not a code edit" in result.suggested_fix


def test_unknown_category_requests_investigation(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    diagnosis = _diagnosis(
        category="unknown", error_type="UnknownError",
        root_cause="No identifiable Python exception was found in the log.",
        affected_file=None, affected_line=None,
    )
    result = FixerAgent().propose(_incident(), diagnosis)
    assert result.proposed_diff is None
    assert result.affected_file is None
    assert "insufficient evidence" in result.suggested_fix.lower()


def test_missing_source_yields_suggestion_only(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    diagnosis = _diagnosis(affected_file="ghost.py", affected_line=3)
    result = FixerAgent().propose(_incident(), diagnosis)
    assert result.affected_file is None  # never invented
    assert result.proposed_diff is None
    assert "not retrieved" in result.change_explanation


def test_path_traversal_source_is_not_read(monkeypatch, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("SECRET_MARKER = 1\n", encoding="utf-8")
    monkeypatch.setattr(settings, "source_root", str(project))

    retriever = ContextRetriever()
    assert retriever.find_source_file("../outside.py") is None

    diagnosis = _diagnosis(affected_file="../outside.py", affected_line=1)
    result = FixerAgent(retriever=retriever).propose(_incident(), diagnosis)
    assert result.affected_file is None
    assert result.proposed_diff is None
    assert "SECRET_MARKER" not in result.model_dump_json()


def test_absolute_path_outside_root_refused(monkeypatch, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "abs_outside.py"
    outside.write_text("X = 1\n", encoding="utf-8")
    monkeypatch.setattr(settings, "source_root", str(project))
    assert ContextRetriever().find_source_file(str(outside)) is None


def test_unknown_fixer_provider_rejected():
    with pytest.raises(ValueError, match="Unknown fixer provider"):
        get_fix_provider("llm")


def test_patch_schema_enforces_pending_review_and_no_extras():
    with pytest.raises(ValidationError):
        PatchProposalResult(
            incident_id="i", diagnosis_id="d", problem_description="p",
            root_cause_explanation="r", suggested_fix="s", change_explanation="c",
            status="applied",  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):
        PatchProposalResult(
            incident_id="i", diagnosis_id="d", problem_description="p",
            root_cause_explanation="r", suggested_fix="s", change_explanation="c",
            applied_code="print(1)",  # extra field: forbidden
        )
