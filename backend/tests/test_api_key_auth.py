"""Access protection tests (Option B: public reads, protected actions).

GET stays public; POST requires the SENTINELOPS_API_KEY value in the
X-API-Key header. The test key is set explicitly in tests/conftest.py.
"""

import io

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app

# Same explicit test value configured in tests/conftest.py.
TEST_API_KEY = "sentinelops-test-key"

client = TestClient(app)

_UPLOAD = ("/api/v1/incidents/upload", b"ValueError: auth probe\n")


def _post_upload(headers: dict | None = None):
    path, content = _UPLOAD
    return client.post(
        path,
        files={"file": ("auth.log", io.BytesIO(content), "text/plain")},
        headers=headers or {},
    )


def test_get_without_key_succeeds() -> None:
    assert client.get("/health").status_code == 200
    assert client.get("/api/v1/incidents").status_code == 200
    assert client.get("/api/v1/dashboard/overview").status_code == 200


def test_post_without_key_is_401() -> None:
    response = _post_upload()
    assert response.status_code == 401


def test_post_with_wrong_key_is_401() -> None:
    missing = _post_upload()
    wrong = _post_upload(headers={"X-API-Key": "definitely-wrong-key"})
    assert wrong.status_code == 401
    # Missing and wrong keys are indistinguishable (no existence leak).
    assert wrong.json() == missing.json()


def test_post_with_correct_key_succeeds() -> None:
    response = _post_upload(headers={"X-API-Key": TEST_API_KEY})
    assert response.status_code == 201
    assert response.json()["id"]


def test_other_state_changing_routes_also_require_key() -> None:
    # Spot-check diagnose + monitoring + workflow approval routes.
    assert client.post("/api/v1/incidents/nope/diagnose").status_code == 401
    assert client.post("/api/v1/monitoring/start").status_code == 401
    assert (
        client.post(
            "/api/v1/workflows/nope/approve",
            json={"reviewer": "tester"},
        ).status_code
        == 401
    )


def test_post_when_api_key_unset_is_503(monkeypatch) -> None:
    monkeypatch.setattr(settings, "api_key", None)
    response = _post_upload(headers={"X-API-Key": TEST_API_KEY})
    assert response.status_code == 503
    # Reads stay public even while protected actions fail closed.
    assert client.get("/health").status_code == 200


def test_post_when_api_key_blank_is_503(monkeypatch) -> None:
    monkeypatch.setattr(settings, "api_key", "")
    response = _post_upload(headers={"X-API-Key": TEST_API_KEY})
    assert response.status_code == 503
