"""API tests for Phase 5 Supervisor workflows + Phase 1-4 preservation."""

import hashlib
import io

from fastapi.testclient import TestClient

import app.routes.workflows as workflow_routes
from app.agents.supervisor import SupervisorAgent
from app.config import settings
from app.main import app
from app.schemas.diagnosis import DiagnosisResult

client = TestClient(app, headers={"X-API-Key": "sentinelops-test-key"})  # test key: tests/conftest.py

SYNTAX_TB = (
    "Traceback (most recent call last):\n"
    '  File "broken.py", line 2, in <module>\n'
    "SyntaxError: invalid syntax\n"
)
UNKNOWN = "00000000-0000-0000-0000-000000000000"


def _upload(content: bytes, filename: str = "error.log") -> str:
    resp = client.post(
        "/api/v1/incidents/upload",
        files={"file": (filename, io.BytesIO(content), "text/plain")},
    )
    assert resp.status_code == 201
    return resp.json()["id"]


def _use_workspace(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    monkeypatch.setattr(settings, "verifier_backend", "workspace")
    monkeypatch.setattr(settings, "allow_workspace_isolation", True)


def _broken_project(tmp_path, content="x = 1\nif x\n    print(x)\n"):
    src = tmp_path / "broken.py"
    src.write_text(content, encoding="utf-8")
    return src


def _start(incident_id: str):
    return client.post(f"/api/v1/incidents/{incident_id}/workflows")


def _awaiting_workflow(monkeypatch, tmp_path, filename="ok.log"):
    src = _broken_project(tmp_path)
    _use_workspace(monkeypatch, tmp_path)
    incident_id = _upload(SYNTAX_TB.encode(), filename)
    resp = _start(incident_id)
    assert resp.status_code == 201
    assert resp.json()["status"] == "awaiting_approval"
    return incident_id, resp.json(), src


# --- end-to-end ---------------------------------------------------------------

def test_successful_end_to_end_orchestration(monkeypatch, tmp_path):
    src = _broken_project(tmp_path)
    digest_before = hashlib.sha256(src.read_bytes()).hexdigest()
    _use_workspace(monkeypatch, tmp_path)
    incident_id = _upload(SYNTAX_TB.encode(), "e2e.log")

    resp = _start(incident_id)
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "awaiting_approval"
    assert data["stage"] == "approval"
    assert data["diagnosis_id"] and data["patch_id"] and data["verification_id"]
    assert data["approval"] is None
    assert data["completed_at"] is None
    assert [e["agent_name"] for e in data["executions"]] == [
        "diagnoser", "fixer", "verifier",
    ]
    assert all(e["status"] == "succeeded" for e in data["executions"])

    # Linked Phase 2-4 records are the real persisted ones.
    diagnosis = client.get(f"/api/v1/incidents/{incident_id}/diagnosis")
    assert diagnosis.json()["id"] == data["diagnosis_id"]
    patch = client.get(f"/api/v1/patches/{data['patch_id']}")
    assert patch.json()["status"] == "pending_review"
    verification = client.get(f"/api/v1/verifications/{data['verification_id']}")
    assert verification.json()["status"] == "passed"
    # Original source untouched by the whole orchestration.
    assert hashlib.sha256(src.read_bytes()).hexdigest() == digest_before


def test_final_report_links_everything_and_applies_nothing(monkeypatch, tmp_path):
    incident_id, data, _ = _awaiting_workflow(monkeypatch, tmp_path, "report.log")
    report = client.get(f"/api/v1/workflows/{data['id']}/report")
    assert report.status_code == 200
    body = report.json()
    assert body["workflow"]["id"] == data["id"]
    assert body["incident"]["id"] == incident_id
    assert body["diagnosis"]["id"] == data["diagnosis_id"]
    assert body["patch"]["id"] == data["patch_id"]
    assert body["verification"]["status"] == "passed"
    assert body["approval"] is None
    assert body["production_patch_applied"] is False
    assert body["deployed"] is False
    assert "awaiting" in body["outcome"]


# --- human approval / rejection -------------------------------------------------

def test_human_approval_records_decision_only(monkeypatch, tmp_path):
    _, data, _ = _awaiting_workflow(monkeypatch, tmp_path, "approve.log")
    resp = client.post(
        f"/api/v1/workflows/{data['id']}/approve",
        json={"reviewer": "alice", "comment": "verified, ship later manually"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "approved"
    assert body["completed_at"] is not None
    assert body["approval"]["decision"] == "approved"
    assert body["approval"]["reviewer"] == "alice"
    assert body["approval"]["patch_id"] == data["patch_id"]
    assert body["approval"]["verification_id"] == data["verification_id"]
    # Approval did NOT apply the patch.
    patch = client.get(f"/api/v1/patches/{data['patch_id']}").json()
    assert patch["status"] == "pending_review"
    assert patch["application_status"] == "not_applied"


def test_human_rejection(monkeypatch, tmp_path):
    _, data, _ = _awaiting_workflow(monkeypatch, tmp_path, "reject.log")
    resp = client.post(
        f"/api/v1/workflows/{data['id']}/reject",
        json={"reviewer": "bob", "comment": "not now"},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "rejected"
    assert resp.json()["approval"]["decision"] == "rejected"
    # Conflicting later decision is refused.
    again = client.post(
        f"/api/v1/workflows/{data['id']}/approve", json={"reviewer": "alice"}
    )
    assert again.status_code == 409


def test_duplicate_approval_requests_conflict(monkeypatch, tmp_path):
    _, data, _ = _awaiting_workflow(monkeypatch, tmp_path, "dupapprove.log")
    first = client.post(
        f"/api/v1/workflows/{data['id']}/approve", json={"reviewer": "alice"}
    )
    assert first.status_code == 200
    second = client.post(
        f"/api/v1/workflows/{data['id']}/approve", json={"reviewer": "alice"}
    )
    assert second.status_code == 409
    conflict = client.post(
        f"/api/v1/workflows/{data['id']}/reject", json={"reviewer": "bob"}
    )
    assert conflict.status_code == 409


def test_client_supplied_state_is_not_trusted(monkeypatch, tmp_path):
    _, data, _ = _awaiting_workflow(monkeypatch, tmp_path, "untrusted.log")
    forged = client.post(
        f"/api/v1/workflows/{data['id']}/approve",
        json={"reviewer": "alice", "status": "approved"},
    )
    assert forged.status_code == 422
    blank = client.post(
        f"/api/v1/workflows/{data['id']}/approve", json={"reviewer": "  "}
    )
    assert blank.status_code == 422
    fetched = client.get(f"/api/v1/workflows/{data['id']}").json()
    assert fetched["status"] == "awaiting_approval"
    assert fetched["approval"] is None


# --- agent failures ---------------------------------------------------------------

class _BoomDiagnoser:
    def diagnose(self, incident):
        raise RuntimeError("diagnoser exploded")


class _OkDiagnoser:
    def diagnose(self, incident):
        return DiagnosisResult(
            incident_id=incident.id, error_type="ValueError",
            category="invalid_value", root_cause="bad value",
            explanation="bad value", confidence=0.5, severity="low",
            status="completed", provider="stub",
        )


class _BoomFixer:
    def propose(self, incident, diagnosis):
        raise RuntimeError("fixer exploded")


def test_diagnoser_failure_marks_workflow_failed(monkeypatch):
    monkeypatch.setattr(
        workflow_routes, "get_supervisor_agent",
        lambda: SupervisorAgent(diagnoser=_BoomDiagnoser()),
    )
    incident_id = _upload(b"ValueError: bad\n", "diagfail.log")
    resp = _start(incident_id)
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "failed"
    assert "Diagnoser failed" in data["error"]
    assert data["diagnosis_id"] is None
    assert data["executions"][0]["agent_name"] == "diagnoser"
    assert data["executions"][0]["status"] == "failed"
    # Approval impossible; retry is controlled and fails the same way.
    assert client.post(
        f"/api/v1/workflows/{data['id']}/approve", json={"reviewer": "a"}
    ).status_code == 409
    retried = client.post(f"/api/v1/workflows/{data['id']}/retry")
    assert retried.status_code == 200
    assert retried.json()["status"] == "failed"
    assert retried.json()["retry_count"] == 1


def test_fixer_failure_preserves_diagnosis(monkeypatch):
    monkeypatch.setattr(
        workflow_routes, "get_supervisor_agent",
        lambda: SupervisorAgent(diagnoser=_OkDiagnoser(), fixer=_BoomFixer()),
    )
    incident_id = _upload(b"ValueError: bad\n", "fixfail.log")
    resp = _start(incident_id)
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "failed"
    assert data["stage"] == "patch_generation"
    assert data["diagnosis_id"] is not None
    assert data["patch_id"] is None
    # Previous agent result is preserved and readable.
    diagnosis = client.get(f"/api/v1/incidents/{incident_id}/diagnosis")
    assert diagnosis.status_code == 200
    assert diagnosis.json()["id"] == data["diagnosis_id"]


def test_verifier_failure_blocks_approval(monkeypatch, tmp_path):
    # Patch applies in the workspace, but the copied project tests fail.
    _broken_project(tmp_path)
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_broken.py").write_text(
        "def test_nope():\n    assert False\n", encoding="utf-8"
    )
    _use_workspace(monkeypatch, tmp_path)
    incident_id = _upload(SYNTAX_TB.encode(), "verfail.log")
    resp = _start(incident_id)
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "verification_failed"
    verification = client.get(
        f"/api/v1/verifications/{data['verification_id']}"
    ).json()
    assert verification["status"] == "failed"
    approve = client.post(
        f"/api/v1/workflows/{data['id']}/approve", json={"reviewer": "alice"}
    )
    assert approve.status_code == 409
    assert client.get(f"/api/v1/workflows/{data['id']}").json()["approval"] is None


def test_inconclusive_verification_blocks_approval(monkeypatch):
    # Default security posture: no workspace opt-in -> fails closed.
    monkeypatch.setattr(settings, "verifier_backend", "auto")
    monkeypatch.setattr(settings, "allow_workspace_isolation", False)
    incident_id = _upload(SYNTAX_TB.encode(), "inconclusive.log")
    resp = _start(incident_id)
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "verification_failed"
    assert data["status"] != "verified"
    verification = client.get(
        f"/api/v1/verifications/{data['verification_id']}"
    ).json()
    assert verification["status"] == "inconclusive"
    assert verification["commands"] == []
    approve = client.post(
        f"/api/v1/workflows/{data['id']}/approve", json={"reviewer": "alice"}
    )
    assert approve.status_code == 409


# --- duplicates, missing, invalid transitions -------------------------------------

def test_missing_incident_and_workflow_404():
    assert _start(UNKNOWN).status_code == 404
    assert client.get(f"/api/v1/workflows/{UNKNOWN}").status_code == 404
    assert client.get(f"/api/v1/workflows/{UNKNOWN}/history").status_code == 404
    assert client.get(f"/api/v1/workflows/{UNKNOWN}/report").status_code == 404
    assert client.post(
        f"/api/v1/workflows/{UNKNOWN}/approve", json={"reviewer": "a"}
    ).status_code == 404
    assert client.get(f"/api/v1/incidents/{UNKNOWN}/workflows").status_code == 404


def test_duplicate_workflow_request_conflicts(monkeypatch, tmp_path):
    incident_id, data, _ = _awaiting_workflow(monkeypatch, tmp_path, "dupwf.log")
    second = _start(incident_id)
    assert second.status_code == 409
    assert data["id"] in second.json()["detail"]
    listed = client.get(f"/api/v1/incidents/{incident_id}/workflows").json()
    assert [w["id"] for w in listed] == [data["id"]]


def test_invalid_state_transitions_conflict(monkeypatch, tmp_path):
    _, data, _ = _awaiting_workflow(monkeypatch, tmp_path, "transitions.log")
    # Retry is only for failed workflows.
    assert client.post(f"/api/v1/workflows/{data['id']}/retry").status_code == 409
    approved = client.post(
        f"/api/v1/workflows/{data['id']}/approve", json={"reviewer": "alice"}
    )
    assert approved.status_code == 200
    # Terminal workflows cannot be cancelled or retried.
    assert client.post(f"/api/v1/workflows/{data['id']}/cancel").status_code == 409
    assert client.post(f"/api/v1/workflows/{data['id']}/retry").status_code == 409


# --- persistence, history, list ------------------------------------------------------

def test_workflow_persistence_history_and_listing(monkeypatch, tmp_path):
    incident_id, data, _ = _awaiting_workflow(monkeypatch, tmp_path, "history.log")

    fetched = client.get(f"/api/v1/workflows/{data['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == data["id"]

    history = client.get(f"/api/v1/workflows/{data['id']}/history")
    assert history.status_code == 200
    body = history.json()
    assert [t["to_status"] for t in body["transitions"]] == [
        "pending", "diagnosing", "diagnosed", "generating_patch",
        "patch_generated", "verifying", "verified", "awaiting_approval",
    ]
    assert body["transitions"][0]["from_status"] is None
    assert len(body["executions"]) == 3

    listed = client.get("/api/v1/workflows", params={"incident_id": incident_id})
    assert [w["id"] for w in listed.json()] == [data["id"]]
    by_status = client.get(
        "/api/v1/workflows", params={"status": "awaiting_approval"}
    )
    assert data["id"] in [w["id"] for w in by_status.json()]
    bad_status = client.get("/api/v1/workflows", params={"status": "hacked"})
    assert bad_status.status_code == 422


# --- cancellation and retry -----------------------------------------------------------

def test_cancellation_and_terminal_guards(monkeypatch, tmp_path):
    incident_id, data, _ = _awaiting_workflow(monkeypatch, tmp_path, "cancel.log")
    cancelled = client.post(f"/api/v1/workflows/{data['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["completed_at"] is not None
    assert client.post(
        f"/api/v1/workflows/{data['id']}/approve", json={"reviewer": "a"}
    ).status_code == 409
    assert client.post(f"/api/v1/workflows/{data['id']}/cancel").status_code == 409
    # A terminal workflow no longer blocks a new workflow for the incident.
    _use_workspace(monkeypatch, tmp_path)
    again = _start(incident_id)
    assert again.status_code == 201
    assert again.json()["id"] != data["id"]


def test_retry_resumes_from_preserved_results(monkeypatch, tmp_path):
    _broken_project(tmp_path)
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    monkeypatch.setattr(settings, "verifier_backend", "auto")
    monkeypatch.setattr(settings, "allow_workspace_isolation", False)
    incident_id = _upload(SYNTAX_TB.encode(), "retry.log")
    first = _start(incident_id).json()
    assert first["status"] == "verification_failed"
    old_verification_id = first["verification_id"]

    # Operator now explicitly enables workspace isolation; retry re-verifies
    # the SAME preserved patch instead of starting over.
    monkeypatch.setattr(settings, "verifier_backend", "workspace")
    monkeypatch.setattr(settings, "allow_workspace_isolation", True)
    retried = client.post(f"/api/v1/workflows/{first['id']}/retry")
    assert retried.status_code == 200
    data = retried.json()
    assert data["status"] == "awaiting_approval"
    assert data["retry_count"] == 1
    assert data["diagnosis_id"] == first["diagnosis_id"]
    assert data["patch_id"] == first["patch_id"]
    assert data["verification_id"] != old_verification_id
    # Previous verification report is preserved, not overwritten.
    old = client.get(f"/api/v1/verifications/{old_verification_id}")
    assert old.status_code == 200
    assert old.json()["status"] == "inconclusive"
    agents = [(e["agent_name"], e["status"]) for e in data["executions"]]
    assert ("diagnoser", "skipped") in agents
    assert ("fixer", "skipped") in agents
    verifier_attempts = [e for e in data["executions"] if e["agent_name"] == "verifier"]
    assert [e["attempt"] for e in verifier_attempts] == [1, 2]


# --- Phase 1-4 preservation --------------------------------------------------------------

def test_phase1_to_4_endpoints_still_work():
    assert client.get("/health").json()["status"] == "healthy"
    incident_id = _upload(SYNTAX_TB.encode(), "preserve.log")
    assert client.post(f"/api/v1/incidents/{incident_id}/diagnose").status_code == 201
    patch = client.post(f"/api/v1/incidents/{incident_id}/patches")
    assert patch.status_code == 201
    patch_id = patch.json()["id"]
    assert client.get(f"/api/v1/patches/{patch_id}").status_code == 200
    verify = client.post(f"/api/v1/patches/{patch_id}/verify")
    assert verify.status_code == 201  # default posture: inconclusive, still 201
    assert client.get(f"/api/v1/patches/{patch_id}/verification").status_code == 200
