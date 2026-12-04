"""Unit tests for the Phase 4 Verifier Agent and patch applier."""

import hashlib
from types import SimpleNamespace

import pytest

from app.agents.verifier import VerifierAgent
from app.config import settings
from app.services.patch_applier import (
    PatchApplyError,
    PatchValidationError,
    apply_patch,
    parse_unified_diff,
)

GOOD_DIFF = (
    "--- a/broken.py\n"
    "+++ b/broken.py\n"
    "@@ -1,3 +1,3 @@\n"
    " x = 1\n"
    "-if x\n"
    "+if x:\n"
    "     print(x)\n"
)


def _patch(**overrides):
    base = dict(
        id="patch-1", incident_id="inc-1", affected_file="broken.py",
        diff_available=True, proposed_diff=GOOD_DIFF,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _incident():
    return SimpleNamespace(id="inc-1")


def _project(tmp_path, content="x = 1\nif x\n    print(x)\n", with_tests=None):
    (tmp_path / "broken.py").write_text(content, encoding="utf-8")
    if with_tests is not None:
        tests = tmp_path / "tests"
        tests.mkdir()
        (tests / "test_broken.py").write_text(with_tests, encoding="utf-8")
    return tmp_path / "broken.py"


def _use_workspace(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    monkeypatch.setattr(settings, "verifier_backend", "workspace")
    monkeypatch.setattr(settings, "allow_workspace_isolation", True)


def _hash(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- patch parser / applier ---------------------------------------------------

def test_parse_and_apply_good_diff():
    parsed = parse_unified_diff(GOOD_DIFF, expected_target="broken.py")
    assert parsed.target_path == "broken.py"
    out = apply_patch(["x = 1", "if x", "    print(x)"], parsed)
    assert out == ["x = 1", "if x:", "    print(x)"]


@pytest.mark.parametrize(
    "diff",
    [
        "not a diff at all\n",
        "--- a/broken.py\n+++ b/../evil.py\n@@ -1,1 +1,1 @@\n-x\n+y\n",
        "--- a/broken.py\n+++ b/C:/evil.py\n@@ -1,1 +1,1 @@\n-x\n+y\n",
        "--- a/broken.py\n+++ b//etc/passwd\n@@ -1,1 +1,1 @@\n-x\n+y\n",
        "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1,1 @@\n+new\n",
        "--- a/a.py\n+++ b/a.py\n@@ -1,1 +1,1 @@\n-x\n+y\n--- a/b.py\n+++ b/b.py\n@@ -1,1 +1,1 @@\n-x\n+y\n",
    ],
)
def test_parser_rejects_unsafe_or_malformed_diffs(diff):
    with pytest.raises(PatchValidationError):
        parse_unified_diff(diff)


def test_parser_rejects_target_mismatch():
    with pytest.raises(PatchValidationError, match="does not match"):
        parse_unified_diff(GOOD_DIFF, expected_target="other.py")


def test_apply_context_mismatch_raises():
    parsed = parse_unified_diff(GOOD_DIFF, expected_target="broken.py")
    with pytest.raises(PatchApplyError):
        apply_patch(["totally", "different", "content"], parsed)


# --- verifier agent -------------------------------------------------------------

def test_valid_patch_verification_passes_and_original_unchanged(monkeypatch, tmp_path):
    src = _project(tmp_path)
    _use_workspace(monkeypatch, tmp_path)
    before = _hash(src)

    result = VerifierAgent().verify(_patch(), _incident())

    assert result.status == "passed"
    assert result.patch_applied is True
    assert result.isolation_backend == "workspace"
    assert result.isolation_level == "workspace_only"
    assert result.commands and result.commands[0].name == "syntax_check"
    assert result.commands[0].exit_code == 0
    assert _hash(src) == before


def test_valid_patch_with_project_tests_passes(monkeypatch, tmp_path):
    test_code = (
        "import pathlib, sys\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))\n"
        "import broken\n"
        "def test_value():\n"
        "    assert broken.x == 1\n"
    )
    _project(tmp_path, with_tests=test_code)
    _use_workspace(monkeypatch, tmp_path)

    result = VerifierAgent().verify(_patch(), _incident())
    assert result.status == "passed"
    assert [c.name for c in result.commands] == ["syntax_check", "project_tests"]
    assert all(c.exit_code == 0 for c in result.commands)


def test_suggestion_only_proposal_is_inconclusive(monkeypatch, tmp_path):
    _project(tmp_path)
    _use_workspace(monkeypatch, tmp_path)
    result = VerifierAgent().verify(
        _patch(diff_available=False, proposed_diff=None), _incident()
    )
    assert result.status == "inconclusive"
    assert result.error == "no_diff"
    assert result.commands == []


def test_invalid_patch_format_fails(monkeypatch, tmp_path):
    _project(tmp_path)
    _use_workspace(monkeypatch, tmp_path)
    result = VerifierAgent().verify(_patch(proposed_diff="garbage\n"), _incident())
    assert result.status == "failed"
    assert result.stage == "validation"
    assert result.patch_applied is False


def test_unsafe_target_path_fails(monkeypatch, tmp_path):
    _project(tmp_path)
    _use_workspace(monkeypatch, tmp_path)
    diff = GOOD_DIFF.replace("b/broken.py", "b/../evil.py")
    result = VerifierAgent().verify(
        _patch(affected_file="../evil.py", proposed_diff=diff), _incident()
    )
    assert result.status == "failed"
    assert result.stage == "validation"


def test_patch_application_failure(monkeypatch, tmp_path):
    _project(tmp_path, content="completely = 'different'\n")
    _use_workspace(monkeypatch, tmp_path)
    result = VerifierAgent().verify(_patch(), _incident())
    assert result.status == "failed"
    assert result.stage == "apply"
    assert result.patch_applied is False


def test_failing_project_tests_fail_verification(monkeypatch, tmp_path):
    _project(tmp_path, with_tests="def test_nope():\n    assert False\n")
    _use_workspace(monkeypatch, tmp_path)
    result = VerifierAgent().verify(_patch(), _incident())
    assert result.status == "failed"
    assert result.stage == "checks"
    assert result.patch_applied is True
    test_cmd = [c for c in result.commands if c.name == "project_tests"][0]
    assert test_cmd.exit_code not in (0, None)


def test_timeout_is_captured_as_failure(monkeypatch, tmp_path):
    _project(
        tmp_path,
        with_tests="import time\ndef test_slow():\n    time.sleep(3)\n",
    )
    _use_workspace(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "verifier_timeout_seconds", 1)
    result = VerifierAgent().verify(_patch(), _incident())
    assert result.status == "failed"
    slow = [c for c in result.commands if c.name == "project_tests"][0]
    assert slow.timed_out is True
    assert slow.exit_code is None


def test_isolation_unavailable_fails_closed(monkeypatch, tmp_path):
    _project(tmp_path)
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    # No container runtime on this machine; default auto must not execute.
    monkeypatch.setattr(settings, "verifier_backend", "container")
    monkeypatch.setattr(settings, "allow_workspace_isolation", False)
    result = VerifierAgent().verify(_patch(), _incident())
    assert result.status == "inconclusive"
    assert result.stage == "isolation"
    assert result.commands == []


def test_default_auto_without_workspace_optin_is_inconclusive(monkeypatch, tmp_path):
    _project(tmp_path)
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    monkeypatch.setattr(settings, "verifier_backend", "auto")
    monkeypatch.setattr(settings, "allow_workspace_isolation", False)
    result = VerifierAgent().verify(_patch(), _incident())
    assert result.status == "inconclusive"
    assert "fails closed" in (result.error or "")


def test_environment_secrets_not_exposed_to_checks(monkeypatch, tmp_path):
    test_code = (
        "import os\n"
        "def test_env_clean():\n"
        "    assert os.environ.get('SENTINELOPS_LEAK_TEST') is None\n"
    )
    _project(tmp_path, with_tests=test_code)
    _use_workspace(monkeypatch, tmp_path)
    monkeypatch.setenv("SENTINELOPS_LEAK_TEST", "should-not-leak")
    result = VerifierAgent().verify(_patch(), _incident())
    assert result.status == "passed"
