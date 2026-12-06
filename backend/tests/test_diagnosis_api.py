"""API tests for Phase 2 diagnosis endpoints + Phase 1 preservation."""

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


def _create_incident(content: bytes = NAMEERROR_TB.encode(), filename: str = "error.log") -> str:
    resp = _upload(content, filename)
    assert resp.status_code == 201
    return resp.json()["id"]


def test_diagnose_nameerror_incident():
    incident_id = _create_incident()
    resp = client.post(f"/api/v1/incidents/{incident_id}/diagnose")
    assert resp.status_code == 201
    data = resp.json()
    assert data["id"]
    assert data["incident_id"] == incident_id
    assert data["error_type"] == "NameError"
    assert data["category"] == "undefined_name"
    assert "total_price" in data["root_cause"]
    assert data["explanation"]
    assert 0.0 <= data["confidence"] <= 1.0
    assert data["confidence"] >= 0.7
    assert data["status"] == "completed"
    assert data["provider"] == "offline"
    assert data["primary_location"]["file"] == "app.py"
    assert data["primary_location"]["line"] == 10
    assert data["evidence"]
    assert data["suggested_checks"]
    # Phase 2 must not produce code fixes
    assert "patch" not in data
    assert "fixed_code" not in data


def test_diagnosis_persisted_and_readable():
    incident_id = _create_incident()
    created = client.post(f"/api/v1/incidents/{incident_id}/diagnose")
    assert created.status_code == 201

    fetched = client.get(f"/api/v1/incidents/{incident_id}/diagnosis")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == created.json()["id"]
    assert fetched.json()["category"] == created.json()["category"]

    # Incident status transitions detected -> diagnosed; Phase 1 fields intact
    incident = client.get(f"/api/v1/incidents/{incident_id}")
    assert incident.status_code == 200
    assert incident.json()["status"] == "diagnosed"
    assert incident.json()["error_type"] == "NameError"


def test_diagnose_unknown_incident_404():
    resp = client.post("/api/v1/incidents/00000000-0000-0000-0000-000000000000/diagnose")
    assert resp.status_code == 404


def test_get_diagnosis_before_diagnosing_404():
    incident_id = _create_incident(b"ValueError: bad\n", filename="fresh.log")
    resp = client.get(f"/api/v1/incidents/{incident_id}/diagnosis")
    assert resp.status_code == 404
    assert "not been diagnosed" in resp.json()["detail"]


def test_get_diagnosis_unknown_incident_404():
    resp = client.get("/api/v1/incidents/00000000-0000-0000-0000-000000000000/diagnosis")
    assert resp.status_code == 404


def test_diagnose_missing_source_still_succeeds():
    tb = (
        "Traceback (most recent call last):\n"
        '  File "no_such_module_xyz.py", line 3, in <module>\n'
        "    boom()\n"
        "ValueError: exploded\n"
    )
    incident_id = _create_incident(tb.encode(), filename="missing_src.log")
    resp = client.post(f"/api/v1/incidents/{incident_id}/diagnose")
    assert resp.status_code == 201
    data = resp.json()
    assert data["category"] == "invalid_value"
    assert any("no_such_module_xyz.py" in note for note in data["missing_context"])
    assert any(e["kind"] == "missing_source" for e in data["evidence"])


def test_diagnose_uses_retrieved_source(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    lines = [f"# line {i}" for i in range(1, 10)] + ["    print(total_price)"]
    (tmp_path / "app.py").write_text("\n".join(lines) + "\n", encoding="utf-8")

    incident_id = _create_incident()
    resp = client.post(f"/api/v1/incidents/{incident_id}/diagnose")
    assert resp.status_code == 201
    data = resp.json()
    assert any(e["kind"] == "source_snippet" and "total_price" in (e["snippet"] or "")
               for e in data["evidence"])
    assert data["confidence"] >= 0.85


def test_diagnose_unknown_error_log():
    incident_id = _create_incident(b"INFO server started\nINFO handled request\n", filename="info.log")
    resp = client.post(f"/api/v1/incidents/{incident_id}/diagnose")
    assert resp.status_code == 201
    data = resp.json()
    assert data["category"] == "unknown"
    assert data["status"] == "insufficient_evidence"
    assert data["confidence"] <= 0.2


def test_rediagnose_returns_latest():
    incident_id = _create_incident()
    first = client.post(f"/api/v1/incidents/{incident_id}/diagnose")
    second = client.post(f"/api/v1/incidents/{incident_id}/diagnose")
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]

    latest = client.get(f"/api/v1/incidents/{incident_id}/diagnosis")
    assert latest.json()["id"] == second.json()["id"]


def test_phase1_endpoints_still_work():
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "healthy"
    listing = client.get("/api/v1/incidents")
    assert listing.status_code == 200
    assert isinstance(listing.json(), list)
