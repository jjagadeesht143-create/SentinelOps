"""API tests for Phase 3 patch proposals + Phase 1/2 preservation."""

import hashlib
import io

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app

client = TestClient(app, headers={"X-API-Key": "sentinelops-test-key"})  # test key: tests/conftest.py

NAMEERROR_TB = (
    "Traceback (most recent call last):\n"
    '  File "app.py", line 10, in <module>\n'
    "    print(total_price)\n"
    "NameError: name 'total_price' is not defined\n"
)


def _upload(content: bytes, filename: str = "error.log"):
    return client.post(
        "/api/v1/incidents/upload",
        files={"file": (filename, io.BytesIO(content), "text/plain")},
    )


def _diagnosed_incident(content: bytes = NAMEERROR_TB.encode(), filename: str = "error.log") -> tuple[str, str]:
    created = _upload(content, filename)
    assert created.status_code == 201
    incident_id = created.json()["id"]
    diagnosed = client.post(f"/api/v1/incidents/{incident_id}/diagnose")
    assert diagnosed.status_code == 201
    return incident_id, diagnosed.json()["id"]


def test_generate_patch_from_existing_diagnosis():
    incident_id, diagnosis_id = _diagnosed_incident()
    resp = client.post(f"/api/v1/incidents/{incident_id}/patches")
    assert resp.status_code == 201
    data = resp.json()
    assert data["id"]
    assert data["incident_id"] == incident_id
    assert data["diagnosis_id"] == diagnosis_id
    assert data["problem_description"]
    assert data["root_cause_explanation"]
    assert data["status"] == "pending_review"
    assert data["application_status"] == "not_applied"
    assert data["verification_status"] == "not_verified"
    assert data["suggested_fix"]
    assert data["suggested_tests"]
    assert data["created_at"]
    # No source for app.py in the default root: suggestion only, no fabricated diff
    assert data["diff_available"] is False
    assert data["proposed_diff"] is None


def test_patch_persistence_and_retrieval():
    incident_id, _ = _diagnosed_incident()
    created = client.post(f"/api/v1/incidents/{incident_id}/patches")
    assert created.status_code == 201
    patch_id = created.json()["id"]

    by_incident = client.get(f"/api/v1/incidents/{incident_id}/patch")
    assert by_incident.status_code == 200
    assert by_incident.json()["id"] == patch_id

    by_id = client.get(f"/api/v1/patches/{patch_id}")
    assert by_id.status_code == 200
    assert by_id.json()["incident_id"] == incident_id
    assert by_id.json()["id"] == patch_id


def test_get_patch_by_unknown_id_404():
    resp = client.get("/api/v1/patches/00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404


def test_missing_incident_errors():
    unknown = "00000000-0000-0000-0000-000000000000"
    assert client.post(f"/api/v1/incidents/{unknown}/patches").status_code == 404
    assert client.get(f"/api/v1/incidents/{unknown}/patch").status_code == 404


def test_missing_diagnosis_errors():
    created = _upload(b"ValueError: bad\n", filename="undiag.log")
    assert created.status_code == 201
    incident_id = created.json()["id"]

    generate = client.post(f"/api/v1/incidents/{incident_id}/patches")
    assert generate.status_code == 409
    assert "no diagnosis" in generate.json()["detail"].lower()

    fetch = client.get(f"/api/v1/incidents/{incident_id}/patch")
    assert fetch.status_code == 404
    assert "not been diagnosed" in fetch.json()["detail"]


def test_patch_not_generated_yet_404():
    incident_id, _ = _diagnosed_incident(b"TypeError: wrong type\n", filename="nopatch.log")
    resp = client.get(f"/api/v1/incidents/{incident_id}/patch")
    assert resp.status_code == 404
    assert "no patch proposal yet" in resp.json()["detail"]


def test_regenerate_returns_latest_by_incident():
    incident_id, _ = _diagnosed_incident()
    first = client.post(f"/api/v1/incidents/{incident_id}/patches")
    second = client.post(f"/api/v1/incidents/{incident_id}/patches")
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]
    latest = client.get(f"/api/v1/incidents/{incident_id}/patch")
    assert latest.json()["id"] == second.json()["id"]


def test_diff_generated_and_source_unchanged(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    src = tmp_path / "broken.py"
    src.write_text("x = 1\nif x\n    print(x)\n", encoding="utf-8")
    digest_before = hashlib.sha256(src.read_bytes()).hexdigest()

    tb = (
        "Traceback (most recent call last):\n"
        '  File "broken.py", line 2, in <module>\n'
        "SyntaxError: invalid syntax\n"
    )
    incident_id, _ = _diagnosed_incident(tb.encode(), filename="syntax.log")
    resp = client.post(f"/api/v1/incidents/{incident_id}/patches")
    assert resp.status_code == 201
    data = resp.json()
    assert data["diff_available"] is True
    assert "+if x:" in data["proposed_diff"]
    assert data["affected_file"] == "broken.py"
    assert hashlib.sha256(src.read_bytes()).hexdigest() == digest_before


def test_unknown_source_file_safe_suggestion(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    tb = (
        "Traceback (most recent call last):\n"
        '  File "ghost_module.py", line 3, in <module>\n'
        "ValueError: exploded\n"
    )
    incident_id, _ = _diagnosed_incident(tb.encode(), filename="ghost.log")
    resp = client.post(f"/api/v1/incidents/{incident_id}/patches")
    assert resp.status_code == 201
    data = resp.json()
    assert data["affected_file"] is None
    assert data["proposed_diff"] is None
    assert data["diff_available"] is False


def test_path_traversal_traceback_not_followed(monkeypatch, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("SECRET_MARKER = 1\n", encoding="utf-8")
    digest_before = hashlib.sha256(outside.read_bytes()).hexdigest()
    monkeypatch.setattr(settings, "source_root", str(project))

    tb = (
        "Traceback (most recent call last):\n"
        '  File "../outside.py", line 1, in <module>\n'
        "ValueError: exploded\n"
    )
    incident_id, _ = _diagnosed_incident(tb.encode(), filename="traversal.log")
    resp = client.post(f"/api/v1/incidents/{incident_id}/patches")
    assert resp.status_code == 201
    data = resp.json()
    assert data["proposed_diff"] is None
    assert "SECRET_MARKER" not in str(data)
    assert hashlib.sha256(outside.read_bytes()).hexdigest() == digest_before


def test_phase1_and_phase2_endpoints_still_work():
    assert client.get("/health").json()["status"] == "healthy"
    assert client.get("/api/v1/incidents").status_code == 200
    incident_id, diagnosis_id = _diagnosed_incident()
    fetched = client.get(f"/api/v1/incidents/{incident_id}/diagnosis")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == diagnosis_id
    assert client.get(f"/api/v1/incidents/{incident_id}").json()["status"] == "diagnosed"
