"""Phase 6B tests: WebSocket delivery, ping/pong, disconnect, redaction."""

import io

from fastapi.testclient import TestClient

from app.main import app
from app.services.event_bus import event_bus
from app.services.redaction import redact_payload

client = TestClient(app, headers={"X-API-Key": "sentinelops-test-key"})  # test key: tests/conftest.py


def test_websocket_welcome_and_recent_events():
    # An upload first records an incident.created event in the recent ring.
    resp = client.post(
        "/api/v1/incidents/upload",
        files={"file": ("ws.log", io.BytesIO(b"ValueError: ws seed\n"), "text/plain")},
    )
    assert resp.status_code == 201
    with client.websocket_connect("/api/v1/ws/events") as ws:
        welcome = ws.receive_json()
        assert welcome["type"] == "connection.established"
        recent_types = [e["type"] for e in welcome["data"]["recent"]]
        assert "incident.created" in recent_types


def test_websocket_ping_pong():
    with client.websocket_connect("/api/v1/ws/events") as ws:
        welcome = ws.receive_json()
        assert welcome["type"] == "connection.established"
        ws.send_text("ping")
        reply = ws.receive_json()
        assert reply["type"] == "pong"


def test_websocket_disconnect_is_graceful():
    with client.websocket_connect("/api/v1/ws/events") as ws:
        ws.receive_json()
        assert event_bus.connection_count >= 1
    # After the context exits the connection must be cleaned up promptly.
    assert event_bus.connection_count == 0


def test_broadcast_payloads_are_redacted():
    cleaned = redact_payload(
        {"error_message": "failed password=hunter2", "api_key": "abc123", "status": "detected"}
    )
    assert "hunter2" not in cleaned["error_message"]
    assert cleaned["api_key"] == "***REDACTED***"
    assert cleaned["status"] == "detected"
    # Recorded recent events never carry the secret either.
    event_bus.broadcast_sync("incident.created", {"incident_id": "x", "note": "token=supersecret"})
    recent = event_bus.recent_events(limit=5)
    assert all("supersecret" not in str(e) for e in recent)
