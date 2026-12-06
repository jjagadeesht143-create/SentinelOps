"""Tests for incident upload, retrieval and listing."""

import io

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app

client = TestClient(app, headers={"X-API-Key": "sentinelops-test-key"})  # test key: tests/conftest.py

SAMPLE_TRACEBACK = (
    "Traceback (most recent call last):\n"
    '  File "app.py", line 10, in <module>\n'
    "    print(undefined_var)\n"
    "NameError: name 'undefined_var' is not defined\n"
)


def _upload(content: bytes, filename: str = "error.log"):
    return client.post(
        "/api/v1/incidents/upload",
        files={"file": (filename, io.BytesIO(content), "text/plain")},
    )


def test_successful_log_upload_creates_incident() -> None:
    response = _upload(SAMPLE_TRACEBACK.encode())
    assert response.status_code == 201
    data = response.json()
    assert data["id"]  # unique incident ID returned
    assert data["filename"] == "error.log"
    assert data["error_type"] == "NameError"
    assert "undefined_var" in data["error_message"]
    assert data["traceback"] is not None
    assert "Traceback (most recent call last)" in data["traceback"]
    assert data["status"] == "detected"
    assert data["severity"] in {"low", "medium", "high"}
    assert data["created_at"]


def test_successful_txt_upload_accepted() -> None:
    response = _upload(b"ValueError: bad value\n", filename="notes.txt")
    assert response.status_code == 201
    assert response.json()["error_type"] == "ValueError"


def test_invalid_file_extension_rejected() -> None:
    response = _upload(b"print('hi')", filename="script.py")
    assert response.status_code == 400
    assert "extension" in response.json()["detail"].lower()

    response_exe = _upload(b"MZ\x90\x00", filename="malware.exe")
    assert response_exe.status_code == 400


def test_empty_file_rejected() -> None:
    response = _upload(b"", filename="empty.log")
    assert response.status_code == 400
    assert "empty" in response.json()["detail"].lower()

    # Whitespace-only also counts as empty
    response_ws = _upload(b"   \n\n  ", filename="blank.log")
    assert response_ws.status_code == 400


def test_oversized_upload_rejected() -> None:
    oversized = b"x" * (settings.max_upload_size_bytes + 1)
    response = _upload(oversized, filename="big.log")
    assert response.status_code == 413


def test_upload_at_exact_size_limit_accepted() -> None:
    # A file exactly at the 2 MB limit must not be rejected for size.
    # Pad a valid error line to exactly the limit.
    header = b"ValueError: at the limit\n"
    content = header + b"x" * (settings.max_upload_size_bytes - len(header))
    assert len(content) == settings.max_upload_size_bytes
    response = _upload(content, filename="limit.log")
    assert response.status_code == 201


def test_incident_retrieval_by_id() -> None:
    created = _upload(SAMPLE_TRACEBACK.encode(), filename="retrieve.log")
    assert created.status_code == 201
    incident_id = created.json()["id"]

    fetched = client.get(f"/api/v1/incidents/{incident_id}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == incident_id
    assert fetched.json()["error_type"] == "NameError"


def test_incident_retrieval_not_found() -> None:
    response = client.get("/api/v1/incidents/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404


def test_incident_listing() -> None:
    created = _upload(b"TypeError: unsupported operand\n", filename="listme.log")
    assert created.status_code == 201
    incident_id = created.json()["id"]

    response = client.get("/api/v1/incidents")
    assert response.status_code == 200
    items = response.json()
    assert isinstance(items, list)
    assert any(item["id"] == incident_id for item in items)


def test_uploaded_filename_is_sanitised() -> None:
    response = _upload(b"ValueError: x\n", filename="../../evil.log")
    assert response.status_code == 201
    # Directory traversal components must be stripped from the stored name
    assert "/" not in response.json()["filename"]
    assert "\\" not in response.json()["filename"]
    assert ".." not in response.json()["filename"]
