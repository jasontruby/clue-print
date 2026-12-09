"""Tests for internal SQLite maintenance tracking, CLI, admin routes, and schedule propagation."""
import json
from unittest.mock import MagicMock

import pytest

from api import status_api
from app import admin_auth
from app.completion_photos import CompletionPhotoStore
from app.history_store import SCHEMA as HISTORY_SCHEMA
from app.maintenance_store import MaintenanceStore, _cli
from app.stage2_sync import Stage2Store


@pytest.fixture
def maint_env(monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_AUTH_PATH", str(tmp_path / "admin_password.json"))
    admin_auth.reset_runtime_state()
    maint = MaintenanceStore(tmp_path / "maintenance.sqlite3")
    maint.initialize()
    stage2 = Stage2Store(tmp_path / "stage2.sqlite3")
    stage2.initialize()
    monkeypatch.setattr(status_api, "maintenance_store", maint)
    monkeypatch.setattr(status_api, "stage2_store", stage2)
    monkeypatch.setattr(
        status_api,
        "printer_configs",
        [
            {"id": 1, "name": "Bedslam", "model": "P1S", "ip": "192.0.2.101", "serial": "DUMMY_SER_001", "access_code": "DUMMY001"},
            {"id": 2, "name": "PLAdriver", "model": "X1E", "ip": "192.0.2.102", "serial": "DUMMY_SER_002", "access_code": "DUMMY002"},
        ],
    )
    monkeypatch.setattr(status_api, "printer_status", {})
    yield maint, stage2, tmp_path
    admin_auth.reset_runtime_state()


def _login(client):
    resp = client.post(
        "/api/admin/session",
        json={"password": "password"},
        headers={"X-Admin-Request": "1"},
    )
    assert resp.status_code == 200


def test_maintenance_store_persists_logs_and_reloads_across_processes(tmp_path):
    db_path = tmp_path / "maintenance.sqlite3"
    reader = MaintenanceStore(db_path)
    reader.initialize()
    assert reader.get(1)["is_down"] is False

    # Simulate a separate CLI process writing to the same SQLite database.
    assert _cli(["--db", str(db_path), "set-down", "1", "--reason", "Nozzle\nclog"]) == 0
    entry = reader.get(1)
    assert entry["is_down"] is True
    assert entry["reason"] == "Nozzle clog"
    assert entry["updated_by"] == "console"

    assert _cli(["--db", str(db_path), "set-active", "1", "--reason", "Replaced nozzle"]) == 0
    entry2 = reader.get(1)
    assert entry2["is_down"] is False
    log = reader.recent_log(limit=10)
    assert [row["action"] for row in log] == ["marked_active", "marked_down"]
    assert log[0]["reason"] == "Replaced nozzle"
    assert log[1]["reason"] == "Nozzle clog"


def test_maintenance_store_validates_inputs(tmp_path):
    store = MaintenanceStore(tmp_path / "maintenance.sqlite3")
    store.initialize()
    with pytest.raises(ValueError, match="positive integer"):
        store.set_status(0, True)
    with pytest.raises(ValueError, match="true or false"):
        store.set_status(1, "yes")
    with pytest.raises(ValueError, match="160 characters"):
        store.set_status(1, True, reason="x" * 161)


def test_admin_maintenance_routes_require_auth_and_propagate_to_status_and_schedule(maint_env):
    client = status_api.app.test_client()

    assert client.get("/api/admin/printers/maintenance").status_code == 401
    assert client.post(
        "/api/admin/printers/1/maintenance",
        json={"is_down": True},
        headers={"X-Admin-Request": "1"},
    ).status_code == 401

    _login(client)

    # Missing CSRF guard header is rejected.
    assert client.post(
        "/api/admin/printers/1/maintenance",
        json={"is_down": True},
    ).status_code == 400

    # Unknown printer returns 404.
    assert client.post(
        "/api/admin/printers/999/maintenance",
        json={"is_down": True},
        headers={"X-Admin-Request": "1"},
    ).status_code == 404

    # Mark printer 1 Down with reason.
    resp = client.post(
        "/api/admin/printers/1/maintenance",
        json={"is_down": True, "reason": "Waiting on extruder"},
        headers={"X-Admin-Request": "1"},
    )
    assert resp.status_code == 200
    assert resp.get_json()["is_down"] is True

    # Status API reflects Down + reason + timestamp without leaking secrets.
    printers = client.get("/api/status/printers").get_json()
    p1 = next(item for item in printers if item["id"] == 1)
    assert p1["is_down"] is True
    assert p1["down_reason"] == "Waiting on extruder"
    assert p1["down_since"] is not None
    assert "DUMMY_SER_" not in json.dumps(printers)

    # Schedule API excludes Down printer from active_printer_count and includes sync_health.
    schedule = client.get("/api/schedule").get_json()
    assert schedule["active_printer_count"] == 1
    assert "sync_health" in schedule

    # Sync health endpoint is readable.
    sync_health = client.get("/api/status/sync/health")
    assert sync_health.status_code == 200
    assert sync_health.get_json()["available"] is True

    # Admin maintenance listing returns printers + audit log without secrets.
    listing = client.get("/api/admin/printers/maintenance")
    assert listing.status_code == 200
    body = listing.get_json()
    assert len(body["printers"]) == 2
    assert body["printers"][0]["is_down"] is True
    assert len(body["log"]) == 1
    assert "DUMMY001" not in json.dumps(body)


def test_hms_error_clears_on_clean_report_or_running_state(monkeypatch):
    monkeypatch.setattr(status_api, "printer_status", {1: {"connected": False}})
    monkeypatch.setattr(status_api, "record_history", lambda printer_id: None)
    userdata = {"printer_id": 1, "serial": "SERIAL_1", "model": "X1E"}

    def send(fields):
        msg = MagicMock()
        msg.payload = json.dumps({"print": fields}).encode()
        status_api.on_message(None, userdata, msg)

    send({"gcode_state": "RUNNING", "hms": [{"attr": 123, "code": 456}]})
    assert status_api.printer_status[1]["hms_error"] is True

    # Delta temperature report without hms field preserves current hms_error.
    send({"nozzle_temper": 215})
    assert status_api.printer_status[1]["hms_error"] is True

    # Explicit empty hms list clears the error.
    send({"hms": []})
    assert status_api.printer_status[1]["hms_error"] is False

    # Re-trigger hms_error, then verify clean RUNNING state clears it.
    send({"hms": [{"attr": 1}]})
    assert status_api.printer_status[1]["hms_error"] is True
    send({"gcode_state": "RUNNING"})
    assert status_api.printer_status[1]["hms_error"] is False


def test_completion_photo_store_supports_separate_photo_db(tmp_path):
    import sqlite3
    from datetime import datetime, timezone
    from app.snapshot_worker import Snapshot

    history_db = tmp_path / "history.sqlite3"
    photo_db = tmp_path / "completion_photos.sqlite3"

    conn = sqlite3.connect(history_db)
    conn.executescript(HISTORY_SCHEMA)
    conn.execute(
        "INSERT INTO print_runs (id, printer_id, printer_name, model, job_name, started_at, ended_at, outcome, last_progress_pct) "
        "VALUES (42, 1, 'Bedslam', 'P1S', 'plate.3mf', '2026-12-08T10:00:00Z', '2026-12-08T11:00:00Z', 'completed', 100)"
    )
    conn.execute(
        "INSERT INTO printer_state (printer_id, printer_name, model, online, state, job_name, progress_pct) "
        "VALUES (1, 'Bedslam', 'P1S', 1, 'finished', 'plate.3mf', 100)"
    )
    conn.commit()
    conn.close()

    store = CompletionPhotoStore(history_db, photo_db_path=photo_db)
    store.initialize()
    assert store.run_id(1, "plate.3mf") == 42

    snap = Snapshot(b"\xff\xd8fake\xff\xd9", datetime.now(timezone.utc), "etag-42")
    store.save(1, 42, snap)
    loaded = store.get(1, 42)
    assert loaded is not None
    assert loaded.jpeg == snap.jpeg

    # Confirm history.sqlite3 itself was not bloated with the photos table.
    hconn = sqlite3.connect(history_db)
    tables = {row[0] for row in hconn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    hconn.close()
    assert "print_completion_snapshots" not in tables
