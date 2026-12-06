"""Phase 6C/6D tests: dashboard APIs, filtering, workflow/approval display."""

import hashlib
import io

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app

client = TestClient(app, headers={"X-API-Key": "sentinelops-test-key"})  # test key: tests/conftest.py

SYNTAX_TB = (
    "Traceback (most recent call last):\n"
    '  File "broken.py", line 2, in <module>\n'
    "SyntaxError: invalid syntax\n"
)


def _upload(content: bytes, filename: str = "error.log") -> dict:
    resp = client.post(
        "/api/v1/incidents/upload",
        files={"file": (filename, io.BytesIO(content), "text/plain")},
    )
    assert resp.status_code == 201
    return resp.json()


def test_dashboard_overview_uses_real_data():
    before = client.get("/api/v1/dashboard/overview").json()
    created = _upload(b"ModuleNotFoundError: No module named 'nope'\n", "dash.log")
    after = client.get("/api/v1/dashboard/overview")
    assert after.status_code == 200
    body = after.json()
    assert body["total_incidents"] == before["total_incidents"] + 1
    assert body["critical_high_incidents"] >= before["critical_high_incidents"] + 1
    assert any(i["id"] == created["id"] for i in body["recent_incidents"])
    assert "verified_fixes" in body and "pending_approvals" in body


def test_dashboard_analytics_shape_and_totals():
    _upload(b"ValueError: analytics seed\n", "analytics.log")
    resp = client.get("/api/v1/dashboard/analytics")
    assert resp.status_code == 200
    body = resp.json()
    assert sum(body["severity_distribution"].values()) == body["total_incidents"]
    assert len(body["incidents_by_day"]) == 14
    assert "verification_stats" in body and "workflow_stats" in body
    assert "category_distribution" in body


def test_dashboard_overview_redacts_secrets():
    _upload(b"ValueError: boom password=hunter2\n", "secret-dash.log")
    body = client.get("/api/v1/dashboard/overview").json()
    assert "hunter2" not in str(body["recent_incidents"])


def test_incident_filtering_search_severity_status():
    _upload(b"NameError: name 'filterme' is not defined\n", "filter-a.log")
    _upload(b"ValueError: other problem\n", "filter-b.log")
    by_search = client.get("/api/v1/incidents?search=filterme")
    assert by_search.status_code == 200
    assert by_search.json()
    assert all("filterme" in i["error_message"] for i in by_search.json())
    by_type = client.get("/api/v1/incidents?error_type=ValueError")
    assert all(i["error_type"] == "ValueError" for i in by_type.json())
    by_severity = client.get("/api/v1/incidents?severity=high")
    assert all(i["severity"] == "high" for i in by_severity.json())
    by_status = client.get("/api/v1/incidents?status=detected")
    assert all(i["status"] == "detected" for i in by_status.json())
    # Unfiltered listing still works (Phase 1 behaviour preserved).
    assert client.get("/api/v1/incidents").status_code == 200


def test_workflow_status_display_data(monkeypatch, tmp_path):
    src = tmp_path / "broken.py"
    src.write_text("x = 1\nif x\n    print(x)\n", encoding="utf-8")
    digest_before = hashlib.sha256(src.read_bytes()).hexdigest()
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    monkeypatch.setattr(settings, "verifier_backend", "workspace")
    monkeypatch.setattr(settings, "allow_workspace_isolation", True)
    incident = _upload(SYNTAX_TB.encode(), "wf-dash.log")
    workflow = client.post(f"/api/v1/incidents/{incident['id']}/workflows")
    assert workflow.status_code == 201
    wf = workflow.json()
    assert wf["status"] == "awaiting_approval"
    # Workflow list + detail expose agent statuses for the dashboard page.
    detail = client.get(f"/api/v1/workflows/{wf['id']}")
    assert detail.status_code == 200
    agents = {e["agent_name"]: e["status"] for e in detail.json()["executions"]}
    assert agents == {"diagnoser": "succeeded", "fixer": "succeeded", "verifier": "succeeded"}
    history = client.get(f"/api/v1/workflows/{wf['id']}/history")
    assert history.json()["transitions"]
    # Dashboard overview counts the pending approval.
    overview = client.get("/api/v1/dashboard/overview").json()
    assert overview["pending_approvals"] >= 1
    assert overview["verified_fixes"] >= 1
    assert hashlib.sha256(src.read_bytes()).hexdigest() == digest_before


def test_approval_status_display_and_no_deployment(monkeypatch, tmp_path):
    src = tmp_path / "broken.py"
    src.write_text("x = 1\nif x\n    print(x)\n", encoding="utf-8")
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    monkeypatch.setattr(settings, "verifier_backend", "workspace")
    monkeypatch.setattr(settings, "allow_workspace_isolation", True)
    incident = _upload(SYNTAX_TB.encode(), "approve-dash.log")
    wf = client.post(f"/api/v1/incidents/{incident['id']}/workflows").json()
    assert wf["status"] == "awaiting_approval"
    approved = client.post(
        f"/api/v1/workflows/{wf['id']}/approve",
        json={"reviewer": "dashboard-tester", "comment": "ok"},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["approval"]["decision"] == "approved"
    report = client.get(f"/api/v1/workflows/{wf['id']}/report").json()
    assert report["approval"]["decision"] == "approved"
    assert report["production_patch_applied"] is False
    assert report["deployed"] is False
    analytics = client.get("/api/v1/dashboard/analytics").json()
    assert analytics["approval_stats"].get("approved", 0) >= 1
    # Patch remains a proposal only.
    patch = client.get(f"/api/v1/incidents/{incident['id']}/patch").json()
    assert patch["status"] == "pending_review"
    assert patch["application_status"] == "not_applied"
