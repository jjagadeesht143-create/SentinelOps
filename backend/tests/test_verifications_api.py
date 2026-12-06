"""API tests for Phase 4 verifications + Phase 1-3 preservation."""

import hashlib
import io

from fastapi.testclient import TestClient

from app.config import settings
from app.database import SessionLocal
from app.main import app
from app.models.patch import PatchProposal

client = TestClient(app, headers={"X-API-Key": "sentinelops-test-key"})  # test key: tests/conftest.py

SYNTAX_TB = (
    "Traceback (most recent call last):\n"
    '  File "broken.py", line 2, in <module>\n'
    "SyntaxError: invalid syntax\n"
)


def _upload(content: bytes, filename: str = "error.log"):
    return client.post(
        "/api/v1/incidents/upload",
        files={"file": (filename, io.BytesIO(content), "text/plain")},
    )


def _patch_for(content: bytes = SYNTAX_TB.encode(), filename: str = "syntax.log") -> tuple[str, str]:
    created = _upload(content, filename)
    assert created.status_code == 201
    incident_id = created.json()["id"]
    assert client.post(f"/api/v1/incidents/{incident_id}/diagnose").status_code == 201
    patched = client.post(f"/api/v1/incidents/{incident_id}/patches")
    assert patched.status_code == 201
    return incident_id, patched.json()["id"]


def _use_workspace(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    monkeypatch.setattr(settings, "verifier_backend", "workspace")
    monkeypatch.setattr(settings, "allow_workspace_isolation", True)


def _corrupt_patch(patch_id: str, **fields) -> None:
    db = SessionLocal()
    try:
        row = db.get(PatchProposal, patch_id)
        for key, value in fields.items():
            setattr(row, key, value)
        db.commit()
    finally:
        db.close()


def test_valid_verification_end_to_end(monkeypatch, tmp_path):
    src = tmp_path / "broken.py"
    src.write_text("x = 1\nif x\n    print(x)\n", encoding="utf-8")
    digest_before = hashlib.sha256(src.read_bytes()).hexdigest()
    _use_workspace(monkeypatch, tmp_path)

    _, patch_id = _patch_for()
    resp = client.post(f"/api/v1/patches/{patch_id}/verify")
    assert resp.status_code == 201
    data = resp.json()
    assert data["id"]
    assert data["patch_id"] == patch_id
    assert data["status"] == "passed"
    assert data["patch_applied"] is True
    assert data["commands"][0]["exit_code"] == 0
    assert data["duration_ms"] >= 0
    assert hashlib.sha256(src.read_bytes()).hexdigest() == digest_before

    latest = client.get(f"/api/v1/patches/{patch_id}/verification")
    assert latest.status_code == 200
    assert latest.json()["id"] == data["id"]

    by_id = client.get(f"/api/v1/verifications/{data['id']}")
    assert by_id.status_code == 200
    assert by_id.json()["status"] == "passed"


def test_verify_missing_patch_404():
    unknown = "00000000-0000-0000-0000-000000000000"
    assert client.post(f"/api/v1/patches/{unknown}/verify").status_code == 404
    assert client.get(f"/api/v1/patches/{unknown}/verification").status_code == 404
    assert client.get(f"/api/v1/verifications/{unknown}").status_code == 404


def test_verification_not_run_yet_404():
    _, patch_id = _patch_for(filename="notverified.log")
    resp = client.get(f"/api/v1/patches/{patch_id}/verification")
    assert resp.status_code == 404
    assert "not been verified" in resp.json()["detail"]


def test_invalid_patch_format_via_api(monkeypatch, tmp_path):
    (tmp_path / "broken.py").write_text("x = 1\nif x\n    print(x)\n", encoding="utf-8")
    _use_workspace(monkeypatch, tmp_path)
    _, patch_id = _patch_for(filename="badformat.log")
    _corrupt_patch(patch_id, proposed_diff="this is not a diff\n", diff_available=True)

    resp = client.post(f"/api/v1/patches/{patch_id}/verify")
    assert resp.status_code == 201
    assert resp.json()["status"] == "failed"
    assert resp.json()["stage"] == "validation"


def test_unsafe_patch_path_via_api(monkeypatch, tmp_path):
    outside = tmp_path / "evil.py"
    outside.write_text("SECRET = 1\n", encoding="utf-8")
    project = tmp_path / "project"
    project.mkdir()
    (project / "broken.py").write_text("x = 1\nif x\n    print(x)\n", encoding="utf-8")
    monkeypatch.setattr(settings, "source_root", str(project))
    monkeypatch.setattr(settings, "verifier_backend", "workspace")
    monkeypatch.setattr(settings, "allow_workspace_isolation", True)

    _, patch_id = _patch_for(filename="unsafe.log")
    diff = (
        "--- a/broken.py\n+++ b/../evil.py\n"
        "@@ -1,3 +1,3 @@\n x = 1\n-if x\n+if x:\n     print(x)\n"
    )
    _corrupt_patch(patch_id, affected_file="../evil.py", proposed_diff=diff, diff_available=True)

    resp = client.post(f"/api/v1/patches/{patch_id}/verify")
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "failed"
    assert "SECRET" not in str(data)
    assert outside.read_text(encoding="utf-8") == "SECRET = 1\n"


def test_suggestion_only_patch_inconclusive_via_api(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    monkeypatch.setattr(settings, "verifier_backend", "workspace")
    monkeypatch.setattr(settings, "allow_workspace_isolation", True)
    tb = (
        "Traceback (most recent call last):\n"
        '  File "app.py", line 10, in <module>\n'
        "    print(total_price)\n"
        "NameError: name 'total_price' is not defined\n"
    )
    _, patch_id = _patch_for(tb.encode(), filename="nameerror.log")
    resp = client.post(f"/api/v1/patches/{patch_id}/verify")
    assert resp.status_code == 201
    assert resp.json()["status"] == "inconclusive"
    assert resp.json()["error"] == "no_diff"


def test_isolation_failure_inconclusive_via_api(monkeypatch, tmp_path):
    (tmp_path / "broken.py").write_text("x = 1\nif x\n    print(x)\n", encoding="utf-8")
    monkeypatch.setattr(settings, "source_root", str(tmp_path))
    monkeypatch.setattr(settings, "verifier_backend", "container")
    monkeypatch.setattr(settings, "allow_workspace_isolation", False)
    _, patch_id = _patch_for(filename="isolation.log")
    resp = client.post(f"/api/v1/patches/{patch_id}/verify")
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "inconclusive"
    assert data["stage"] == "isolation"
    assert data["commands"] == []
    # Persisted and retrievable even though inconclusive
    assert client.get(f"/api/v1/patches/{patch_id}/verification").json()["id"] == data["id"]


def test_phase1_to_3_endpoints_still_work():
    assert client.get("/health").json()["status"] == "healthy"
    incident_id, patch_id = _patch_for(filename="preserve.log")
    assert client.get(f"/api/v1/incidents/{incident_id}").status_code == 200
    assert client.get(f"/api/v1/incidents/{incident_id}/diagnosis").status_code == 200
    assert client.get(f"/api/v1/patches/{patch_id}").status_code == 200
    assert client.get(f"/api/v1/incidents/{incident_id}/patch").status_code == 200
