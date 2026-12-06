"""Phase 6A tests: live log monitoring, dedup, rotation, security."""

import hashlib
import io
import os

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models.incident import Incident
from app.models.monitoring import MonitoringEvent
from app.services.log_monitor import log_monitor, validate_monitor_path
from app.services.redaction import redact_text

client = TestClient(app, headers={"X-API-Key": "sentinelops-test-key"})  # test key: tests/conftest.py

TRACEBACK = (
    "Traceback (most recent call last):\n"
    '  File "app.py", line 10, in <module>\n'
    "    print(undefined_var)\n"
    "NameError: name 'undefined_var' is not defined\n"
)


@pytest.fixture(autouse=True)
def _restore_monitor():
    saved_sources = log_monitor.sources
    saved_config = list(log_monitor._configured_paths)
    yield
    log_monitor.stop_sync()
    log_monitor._sources = saved_sources
    log_monitor._configured_paths = saved_config


def _configure(tmp_path, name="app.log", initial="INFO started\n"):
    log_file = tmp_path / name
    log_file.write_text(initial, encoding="utf-8")
    log_monitor.configure_for_test([str(log_file)], [tmp_path])
    return log_file


def _poll():
    db = SessionLocal()
    try:
        return log_monitor.poll_once(db)
    finally:
        db.close()


def _append(path, text):
    with path.open("a", encoding="utf-8") as handle:
        handle.write(text)


def test_live_log_event_detection(tmp_path):
    log_file = _configure(tmp_path)
    assert _poll().incidents_created == 0  # INFO only, offsets advance
    _append(log_file, TRACEBACK)
    result = _poll()
    assert result.incidents_created == 1
    db = SessionLocal()
    try:
        incident = (
            db.query(Incident)
            .filter(Incident.filename == "app.log")
            .order_by(Incident.created_at.desc())
            .first()
        )
        assert incident is not None
        assert incident.error_type == "NameError"
        assert incident.status == "detected"
        event = (
            db.query(MonitoringEvent)
            .filter(MonitoringEvent.incident_id == incident.id)
            .first()
        )
        assert event is not None and event.event_type == "incident_created"
    finally:
        db.close()


def test_info_only_append_creates_no_incident(tmp_path):
    log_file = _configure(tmp_path)
    _poll()
    _append(log_file, "INFO all good\nDEBUG heartbeat\n")
    assert _poll().incidents_created == 0


def test_duplicate_prevention_on_repoll_and_same_chunk(tmp_path):
    log_file = _configure(tmp_path)
    _poll()
    _append(log_file, TRACEBACK)
    assert _poll().incidents_created == 1
    # Re-polling with no new bytes creates nothing.
    assert _poll().incidents_created == 0
    assert _poll().incidents_created == 0
    # Re-processing the identical chunk at the identical offset is a duplicate.
    db = SessionLocal()
    try:
        source = log_monitor.sources[0]
        before = db.query(Incident).filter(Incident.filename == "app.log").count()
        again = log_monitor.process_chunk(
            db, source, TRACEBACK, start_offset=15, file_id=source.file_id
        )
        # First call at this offset creates (new fingerprint scope), second is skipped.
        assert again is not None
        skipped = log_monitor.process_chunk(
            db, source, TRACEBACK, start_offset=15, file_id=source.file_id
        )
        assert skipped is None
        after = db.query(Incident).filter(Incident.filename == "app.log").count()
        assert after == before + 1
        dup = (
            db.query(MonitoringEvent)
            .filter(MonitoringEvent.event_type == "duplicate_skipped")
            .count()
        )
        assert dup >= 1
    finally:
        db.close()


def test_file_truncation_detected(tmp_path):
    log_file = _configure(tmp_path, initial="INFO x\n" * 50)
    _poll()
    log_file.write_text("ValueError: truncated new error\n", encoding="utf-8")
    result = _poll()
    assert result.incidents_created == 1
    db = SessionLocal()
    try:
        kinds = {e.event_type for e in db.query(MonitoringEvent).all()}
        assert "truncation_detected" in kinds or "rotation_detected" in kinds
    finally:
        db.close()


def test_file_rotation_detected(tmp_path):
    log_file = _configure(tmp_path)
    _poll()
    replacement = tmp_path / "app.log.new"
    replacement.write_text("TypeError: rotated error\n", encoding="utf-8")
    os.replace(replacement, log_file)
    result = _poll()
    assert result.incidents_created == 1
    db = SessionLocal()
    try:
        kinds = {e.event_type for e in db.query(MonitoringEvent).all()}
        assert kinds & {"rotation_detected", "truncation_detected"}
    finally:
        db.close()


def test_missing_log_file_is_recorded_not_fatal(tmp_path):
    missing = tmp_path / "missing.log"
    log_monitor.configure_for_test([str(missing)], [tmp_path])
    result = _poll()
    assert result.incidents_created == 0
    assert log_monitor.sources[0].status == "missing"
    db = SessionLocal()
    try:
        event = (
            db.query(MonitoringEvent)
            .filter(MonitoringEvent.event_type == "file_missing")
            .order_by(MonitoringEvent.created_at.desc())
            .first()
        )
        assert event is not None
    finally:
        db.close()
    # File appearing later is picked up without a restart.
    missing.write_text("KeyError: 'later'\n", encoding="utf-8")
    assert _poll().incidents_created == 1


def test_invalid_and_unauthorized_paths_rejected(tmp_path):
    outside = tmp_path.parent / "outside.log"
    with pytest.raises(ValueError):
        validate_monitor_path(str(outside), [tmp_path])
    with pytest.raises(ValueError):
        validate_monitor_path("../../etc/passwd", [tmp_path])
    with pytest.raises(ValueError):
        validate_monitor_path("", [tmp_path])
    # Traversal that stays inside is resolved, traversal escaping is not.
    with pytest.raises(ValueError):
        validate_monitor_path(str(tmp_path / ".." / "escape.log"), [tmp_path])


def test_symlink_escape_rejected(tmp_path):
    target = tmp_path.parent / "secret.log"
    target.write_text("ValueError: secret\n", encoding="utf-8")
    link = tmp_path / "link.log"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable on this host")
    with pytest.raises(ValueError):
        validate_monitor_path(str(link), [tmp_path])


def test_monitored_file_is_never_modified(tmp_path):
    log_file = _configure(tmp_path)
    _poll()
    _append(log_file, TRACEBACK)
    before = hashlib.sha256(log_file.read_bytes()).hexdigest()
    _poll()
    assert hashlib.sha256(log_file.read_bytes()).hexdigest() == before


def test_secrets_are_redacted_from_incidents_and_events(tmp_path):
    log_file = _configure(tmp_path)
    _poll()
    _append(log_file, "ValueError: failed password=hunter2 api_key=abc123secret\n")
    assert _poll().incidents_created == 1
    db = SessionLocal()
    try:
        incident = (
            db.query(Incident)
            .filter(Incident.filename == "app.log")
            .order_by(Incident.created_at.desc())
            .first()
        )
        assert "hunter2" not in (incident.error_message or "")
        assert "abc123secret" not in (incident.error_message or "")
        event = (
            db.query(MonitoringEvent)
            .filter(MonitoringEvent.incident_id == incident.id)
            .first()
        )
        assert "hunter2" not in (event.message or "")
    finally:
        db.close()
    assert "hunter2" not in redact_text("token=hunter2")


def test_bounded_poll_handles_large_append(tmp_path):
    log_file = _configure(tmp_path)
    _poll()
    _append(log_file, "INFO filler\n" * 5000 + "RuntimeError: bounded boom\n")
    result = _poll()
    # Bounded reads may need several polls; at least no crash and eventually detected.
    total = result.incidents_created
    for _ in range(10):
        if total >= 1:
            break
        total += _poll().incidents_created
    assert total >= 1


def test_monitoring_status_and_events_api(tmp_path):
    _configure(tmp_path)
    _poll()
    status = client.get("/api/v1/monitoring/status")
    assert status.status_code == 200
    body = status.json()
    assert body["source_count"] == 1
    assert body["sources"][0]["label"] == "app.log"
    events = client.get("/api/v1/monitoring/events?limit=5")
    assert events.status_code == 200
    assert isinstance(events.json(), list)
    sources = client.get("/api/v1/monitoring/sources")
    assert sources.status_code == 200
    assert sources.json()["source_count"] == 1


def test_monitoring_poll_api_uses_only_configured_sources(tmp_path):
    log_file = _configure(tmp_path)
    _poll()
    _append(log_file, "IndexError: list index out of range\n")
    # Even with a hostile path parameter, only the configured source is polled.
    resp = client.post("/api/v1/monitoring/poll?path=C:/Windows/win.ini")
    assert resp.status_code == 200
    assert resp.json()["incidents_created"] == 1


def test_monitoring_start_stop_api(tmp_path):
    _configure(tmp_path)
    started = client.post("/api/v1/monitoring/start")
    assert started.status_code == 200
    assert started.json()["running"] is True
    again = client.post("/api/v1/monitoring/start")
    assert again.json()["running"] is True  # idempotent, still one poller
    stopped = client.post("/api/v1/monitoring/stop")
    assert stopped.status_code == 200
    assert stopped.json()["running"] is False
    stopped_again = client.post("/api/v1/monitoring/stop")
    assert stopped_again.json()["running"] is False


def test_upload_still_works_alongside_monitoring():
    resp = client.post(
        "/api/v1/incidents/upload",
        files={"file": ("error.log", io.BytesIO(b"ValueError: upload ok\n"), "text/plain")},
    )
    assert resp.status_code == 201
