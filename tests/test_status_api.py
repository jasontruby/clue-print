import csv
import io
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from app.connection_diagnostics import connection_diagnostic
from app.history_store import HistoryStore
from api import status_api


def test_status_endpoint_returns_allowlisted_redacted_data(monkeypatch):
    monkeypatch.setattr(
        status_api,
        "printer_configs",
        [{
            "id": 1,
            "name": "Printer SERIAL_123",
            "model": "P1S",
            "access_code": "CODE_123",
            "serial": "SERIAL_123",
        }],
    )
    monkeypatch.setattr(
        status_api,
        "printer_status",
        {
            1: {
                "connected": True,
                "print_status": "RUNNING",
                "print_file": "job-CODE_123",
                "print_progress": 40,
                "print_time_remaining": 30,
                "nozzle_temp": 210,
                "bed_temp": 60,
                "ams": [{"name": "PLA SERIAL_123"}],
                "last_updated": None,
                "serial": "SERIAL_123",
                "ip": "192.168.1.10",
            }
        },
    )

    response = status_api.app.test_client().get("/api/status/printers")

    assert response.status_code == 200
    printer = response.get_json()[0]
    assert printer["state"] == "printing"
    assert printer["progress_pct"] == 40
    assert printer["name"] == "Printer [REDACTED]"
    assert "SERIAL_123" not in json.dumps(printer)
    assert "CODE_123" not in json.dumps(printer)
    assert "ip" not in printer
    assert "serial" not in printer


def test_status_api_has_no_raw_or_mutation_routes():
    client = status_api.app.test_client()

    assert client.get("/api/status/raw/1").status_code == 404
    assert client.post("/api/status/reconnect").status_code == 404
    assert client.post("/api/status/mqtt-test/1").status_code == 404


def test_history_routes_require_storage_and_validate_filters(monkeypatch):
    class UnavailableHistory:
        healthy = False

        def health(self):
            return {"available": False, "queued": 0}

    monkeypatch.setattr(status_api, "history_store", UnavailableHistory())
    client = status_api.app.test_client()

    assert client.get("/api/status/history/health").status_code == 503
    assert client.get("/api/status/history/runs").status_code == 503

    class AvailableHistory:
        healthy = True

        def list_runs(self, **filters):
            return {"items": [], "total": 0}

        def list_events(self, **filters):
            return {"items": [], "total": 0}

    monkeypatch.setattr(status_api, "history_store", AvailableHistory())
    monkeypatch.setattr(
        status_api,
        "printer_configs",
        [{"id": 1, "name": "Canary", "model": "P1S"}],
    )
    assert client.get("/api/status/history/runs?printer_id=0").status_code == 400
    assert client.get("/api/status/history/runs?page_size=1000").status_code == 400
    assert client.get("/api/status/history/events?type=publish").status_code == 400
    assert client.get("/api/status/history/runs?printer_id=2").status_code == 200


def test_history_capture_uses_sanitized_dashboard_allowlist(monkeypatch):
    captured = []

    class FakeHistory:
        def submit(self, snapshot):
            captured.append(snapshot)
            return True

    monkeypatch.setattr(
        status_api,
        "printer_configs",
        [{
            "id": 1,
            "name": "Printer SERIAL_123",
            "model": "P1S",
            "access_code": "CODE_123",
            "serial": "SERIAL_123",
            "ip": "192.168.1.10",
        }],
    )
    monkeypatch.setattr(
        status_api,
        "printer_status",
        {
            1: {
                "connected": True,
                "print_status": "RUNNING",
                "print_file": "job-CODE_123",
                "print_progress": 40,
                "print_time_remaining": 30,
                "nozzle_temp": 210,
                "bed_temp": 60,
                "ams": [{"name": "PLA SERIAL_123"}],
                "last_updated": None,
                "serial": "SERIAL_123",
                "ip": "192.168.1.10",
            }
        },
    )
    monkeypatch.setattr(status_api, "history_store", FakeHistory())

    status_api.record_history(1)

    assert len(captured) == 1
    serialized = json.dumps(captured[0])
    assert "SERIAL_123" not in serialized
    assert "CODE_123" not in serialized
    assert "192.168.1.10" not in serialized


def test_history_endpoints_return_persisted_sanitized_records(monkeypatch, tmp_path):
    history = HistoryStore(tmp_path / "history.sqlite3")
    assert history.start()
    monkeypatch.setattr(status_api, "history_store", history)
    monkeypatch.setattr(
        status_api,
        "printer_configs",
        [{
            "id": 1,
            "name": "Printer SERIAL_123",
            "model": "P1S",
            "access_code": "CODE_123",
            "serial": "SERIAL_123",
        }],
    )
    monkeypatch.setattr(
        status_api,
        "printer_status",
        {
            1: {
                "connected": True,
                "print_status": "RUNNING",
                "print_file": "job-CODE_123",
                "print_progress": 40,
                "print_time_remaining": 30,
                "nozzle_temp": 210,
                "bed_temp": 60,
                "ams": [],
                "last_updated": None,
            }
        },
    )
    try:
        status_api.record_history(1)
        history._queue.join()
        client = status_api.app.test_client()
        runs_response = client.get("/api/status/history/runs?q=job")
        events_response = client.get("/api/status/history/events")

        assert runs_response.status_code == 200
        assert events_response.status_code == 200
        run = runs_response.get_json()["items"][0]
        assert run["outcome"] == "in_progress"
        assert "[REDACTED]" in run["job_name"]
        assert events_response.get_json()["items"][0]["event_type"] == "print_started"
        samples_response = client.get(
            f"/api/status/history/runs/{run['id']}/samples"
        )
        assert samples_response.status_code == 200
        serialized = json.dumps([
            runs_response.get_json(),
            events_response.get_json(),
            samples_response.get_json(),
        ])
        assert "SERIAL_123" not in serialized
        assert "CODE_123" not in serialized
    finally:
        history.close()


def test_history_csv_exports_filtered_excel_safe_rows(monkeypatch, tmp_path):
    history = HistoryStore(tmp_path / "history.sqlite3")
    assert history.start()
    history.submit({
        "id": 1,
        "name": " \t=SUM(1,1)",
        "model": "P1S",
        "online": True,
        "state": "printing",
        "job_name": '=HYPERLINK("https://example.invalid","job")',
        "progress_pct": 12,
        "remaining_mins": 20,
        "nozzle_temp": 210,
        "nozzle_target": 220,
        "bed_temp": 60,
        "bed_target": 60,
        "ams_slots": [],
        "access_code": "CODE_123",
        "serial": "SERIAL_123",
        "ip": "192.168.1.10",
        "rtsp_url": "rtspx://SERIAL_123:CODE_123@example.invalid",
    })
    history._queue.join()
    monkeypatch.setattr(status_api, "history_store", history)
    client = status_api.app.test_client()

    try:
        runs_response = client.get(
            "/api/status/history/export.csv?kind=runs&q=HYPERLINK"
        )
        assert runs_response.status_code == 200
        assert runs_response.mimetype == "text/csv"
        assert runs_response.headers["Content-Disposition"] == (
            'attachment; filename="printer-history-runs.csv"'
        )
        assert runs_response.headers["Cache-Control"] == "no-store"
        assert runs_response.data.startswith(b"\xef\xbb\xbf")
        runs = list(csv.reader(
            io.StringIO(runs_response.data.decode("utf-8-sig"), newline="")
        ))
        assert runs[0] == [
            "Started (UTC)", "Ended (UTC)", "Printer", "Printer ID",
            "Model", "Job name", "Outcome", "Progress (%)",
        ]
        assert len(runs) == 2
        assert runs[1][2] == "'  =SUM(1,1)"
        assert runs[1][5] == '\'=HYPERLINK("https://example.invalid","job")'
        assert runs[1][7] == "12.0"
        assert b"CODE_123" not in runs_response.data
        assert b"SERIAL_123" not in runs_response.data
        assert b"192.168.1.10" not in runs_response.data
        assert b"rtspx://" not in runs_response.data
        assert client.post(
            "/api/status/history/export.csv?kind=runs"
        ).status_code == 405

        events_response = client.get(
            "/api/status/history/export.csv?kind=events&state=printing"
        )
        assert events_response.status_code == 200
        events = list(csv.reader(
            io.StringIO(events_response.data.decode("utf-8-sig"), newline="")
        ))
        assert events[0] == [
            "Occurred (UTC)", "Printer", "Printer ID", "Model",
            "Event", "State", "Job name", "Progress (%)",
        ]
        assert len(events) == 3
        assert {row[4] for row in events[1:]} == {"online", "print_started"}
        assert all(row[5] == "printing" for row in events[1:])
        assert all(row[6].startswith("'=HYPERLINK") for row in events[1:])
        assert client.get(
            "/api/status/history/export.csv?kind=invalid"
        ).status_code == 400
    finally:
        history.close()


def test_history_csv_export_rejects_more_than_row_limit(monkeypatch):
    class OversizedHistory:
        healthy = True

        def list_runs(self, **filters):
            assert filters["limit"] == status_api.MAX_HISTORY_EXPORT_ROWS + 1
            return {
                "items": [],
                "total": status_api.MAX_HISTORY_EXPORT_ROWS + 1,
            }

    monkeypatch.setattr(status_api, "history_store", OversizedHistory())
    response = status_api.app.test_client().get(
        "/api/status/history/export.csv?kind=runs"
    )
    assert response.status_code == 413
    assert "add filters" in response.get_json()["error"]


def test_mqtt_connect_callback_requests_full_status_only_for_p1s(monkeypatch):
    monkeypatch.setattr(status_api, "printer_status", {})
    captured = []

    class FakeHistory:
        def submit(self, snapshot):
            captured.append(snapshot)

    monkeypatch.setattr(status_api, "history_store", FakeHistory())
    for printer_id, model in ((1, "P1S"), (2, "X1E")):
        status_api.printer_status[printer_id] = {"connected": False}
        client = MagicMock()
        client.subscribe.return_value = (0, 7)
        client.publish.return_value.rc = 0
        userdata = {
            "printer_id": printer_id,
            "serial": f"SERIAL_{printer_id}",
            "model": model,
        }

        status_api.on_connect(client, userdata, {}, 0)

        client.subscribe.assert_called_once_with(
            f"device/{userdata['serial']}/report"
        )
        if model == "P1S":
            client.publish.assert_called_once()
            topic, payload = client.publish.call_args[0][:2]
            assert topic == f"device/{userdata['serial']}/request"
            assert json.loads(payload)["pushing"]["command"] == "pushall"
        else:
            client.publish.assert_not_called()
    assert captured == []


def test_partial_mqtt_reports_keep_fields_they_do_not_carry(monkeypatch):
    monkeypatch.setattr(status_api, "printer_status", {1: {"connected": False}})
    monkeypatch.setattr(status_api, "record_history", lambda printer_id: None)
    userdata = {"printer_id": 1, "serial": "SERIAL_1", "model": "X1E"}

    def report(fields):
        message = MagicMock()
        message.payload = json.dumps({"print": fields}).encode()
        status_api.on_message(None, userdata, message)

    report({
        "gcode_state": "RUNNING", "gcode_file": "bracket.3mf", "mc_percent": 40,
        "mc_remaining_time": 30, "nozzle_temper": 219.5, "nozzle_target_temper": 220,
        "bed_temper": 54.8, "bed_target_temper": 55,
    })
    report({"mc_percent": 41, "nozzle_temper": 220.4})

    current = status_api.printer_status[1]
    assert current["print_status"] == "RUNNING"
    assert current["print_file"] == "bracket.3mf"
    assert current["print_progress"] == 41
    assert current["nozzle_temp"] == 220.4
    assert current["nozzle_target"] == 220
    assert current["bed_temp"] == 54.8
    assert current["bed_target"] == 55
    assert current["print_time_remaining"] == 30


def test_main_starts_status_server_without_waiting_for_mqtt_connections(monkeypatch):
    events = []
    serve_calls = []

    class BackgroundThread:
        def __init__(self, target, name, daemon):
            events.append(("thread-created", target, name, daemon))

        def start(self):
            events.append("mqtt-thread-started")

    def fake_serve(wsgi_app, **kwargs):
        serve_calls.append((wsgi_app, kwargs))
        events.append("api-started")

    monkeypatch.setattr(status_api, "load_config", lambda: [])
    monkeypatch.setattr(
        status_api, "install_log_redaction", lambda printers: events.append("redacted")
    )
    fake_history = MagicMock()
    fake_history.start.return_value = True
    monkeypatch.setattr(status_api, "HistoryStore", lambda **kwargs: fake_history)
    monkeypatch.setattr(status_api, "Thread", BackgroundThread)
    monkeypatch.setattr(status_api, "serve", fake_serve)

    status_api.main()

    assert events[0] == "redacted"
    assert events[1][0] == "thread-created"
    assert events[2:] == ["mqtt-thread-started", "api-started"]
    assert len(serve_calls) == 1
    wsgi_app, kwargs = serve_calls[0]
    assert wsgi_app is status_api.app
    assert kwargs["host"] == "127.0.0.1"
    assert kwargs["port"] == 5001
    assert kwargs["expose_tracebacks"] is False


def test_connection_diagnostics_follow_login_subscription_reports_and_reconnect(monkeypatch):
    monkeypatch.setattr(status_api, "printer_status", {1: {"connected": False}})
    monkeypatch.setattr(status_api, "record_history", lambda printer_id: None)
    userdata = {"printer_id": 1, "serial": "CANARY_SERIAL", "model": "X1E"}
    client = MagicMock()
    client.subscribe.return_value = (0, 7)
    current = status_api.printer_status[1]

    status_api.on_connect_fail(client, userdata)
    assert current["connection_code"] == "connection_failed"
    status_api.on_connect(client, userdata, {}, 5)
    status_api.on_disconnect(client, userdata, 5)
    assert current["connection_code"] == "authentication_failed"
    assert not current["connected"]
    status_api.on_connect(client, userdata, {}, 0)
    assert current["connection_code"] == "subscribing"
    status_api.on_subscribe(client, userdata, 99, (0,))
    assert current["connection_code"] == "subscribing"
    status_api.on_subscribe(client, userdata, 7, (0,))
    assert current["connection_code"] == "waiting_report"
    client.publish.assert_not_called()

    # Non-telemetry traffic must not make the printer look like it is reporting.
    for payload in ({"info": {"result": "ok"}}, {"print": {}}):
        status_api.on_message(client, userdata, MagicMock(payload=json.dumps(payload)))
        assert current["connection_code"] == "waiting_report"
    status_api.on_message(client, userdata, MagicMock(
        payload=json.dumps({"print": {"gcode_state": "IDLE", "bed_temper": 21}})
    ))
    assert current["connection_code"] == "reporting"
    reported_at = current["last_updated"]
    assert connection_diagnostic(current, "X1E", reported_at)["code"] == "reporting"
    assert connection_diagnostic(
        current, "X1E", reported_at + timedelta(seconds=120)
    )["code"] == "reporting"
    stale = connection_diagnostic(current, "X1E", reported_at + timedelta(seconds=121))
    assert stale["code"] == "stale_report"
    assert stale["last_report_age_seconds"] == 121
    status_api.on_disconnect(client, userdata, 1)
    assert current["connection_code"] == "disconnected"
    status_api.on_connect(client, userdata, {}, 0)
    assert current["connection_code"] == "subscribing"


@pytest.mark.parametrize("subscribe_result,granted_qos", [(4, (0,)), (0, (128,)), (0, ())])
def test_subscription_failures_are_actionable(monkeypatch, subscribe_result, granted_qos):
    monkeypatch.setattr(status_api, "printer_status", {1: {}})
    client = MagicMock()
    client.subscribe.return_value = (subscribe_result, 7)
    userdata = {"printer_id": 1, "serial": "CANARY_SERIAL", "model": "X1E"}
    status_api.on_connect(client, userdata, {}, 0)
    if subscribe_result == 0:
        status_api.on_subscribe(client, userdata, 7, granted_qos)
    assert status_api.printer_status[1]["connection_code"] == "subscription_failed"
    client.publish.assert_not_called()


def test_missing_serial_and_failed_p1s_request_are_reported(monkeypatch):
    monkeypatch.setattr(status_api, "printer_status", {})
    mqtt_client = MagicMock()
    monkeypatch.setattr(status_api.mqtt, "Client", mqtt_client)
    status_api.connect_printer_mqtt({"id": 1, "model": "P1S"})
    mqtt_client.assert_not_called()
    assert status_api.printer_status[1]["connection_code"] == "missing_serial"
    status_api.connect_printer_mqtt({"id": 2, "model": "P1S", "serial": "invalid/#"})
    mqtt_client.assert_not_called()
    assert status_api.printer_status[2]["connection_code"] == "invalid_serial"

    client = MagicMock()
    client.subscribe.return_value = (0, 7)
    client.publish.return_value.rc = 4
    userdata = {"printer_id": 1, "serial": "CANARY_SERIAL", "model": "P1S"}
    status_api.on_connect(client, userdata, {}, 0)
    status_api.on_subscribe(client, userdata, 7, (0,))
    assert status_api.printer_status[1]["connection_code"] == "request_failed"


def test_subscription_exception_is_reported_without_stopping_the_callback(monkeypatch, caplog):
    monkeypatch.setattr(status_api, "printer_status", {1: {}})
    client = MagicMock()
    client.subscribe.side_effect = ValueError("CANARY_SERIAL")
    userdata = {"printer_id": 1, "serial": "CANARY_SERIAL", "model": "P1S"}
    status_api.on_connect(client, userdata, {}, 0)
    assert status_api.printer_status[1]["connection_code"] == "subscription_failed"
    client.publish.assert_not_called()
    assert "CANARY_SERIAL" not in caplog.text


def test_public_diagnostics_do_not_echo_connection_errors_or_model_secrets(monkeypatch):
    printer = {
        "id": 1, "name": "Printer", "model": "CANARY_SERIAL",
        "serial": "CANARY_SERIAL", "access_code": "CANARY_CODE", "ip": "192.168.6.18",
    }
    monkeypatch.setattr(status_api, "printer_configs", [printer])
    monkeypatch.setattr(status_api, "printer_status", {1: {
        "connected": True, "connection_code": "waiting_report",
        "last_updated": datetime.now(timezone.utc),
        "error": "CANARY_SERIAL CANARY_CODE rtspx://private", "subscription_mid": 7,
    }})
    response = status_api.app.test_client().get("/api/status/printers/1")
    assert response.get_json()["connection"]["code"] == "waiting_report"
    for secret in ("CANARY_SERIAL", "CANARY_CODE", "192.168.6.18", "rtspx://", "subscription_mid"):
        assert secret not in response.get_data(as_text=True)


def test_mqtt_history_gate_throttles_unchanged_reports(monkeypatch):
    recorded = []
    monkeypatch.setattr(status_api, "printer_status", {1: {"connected": False}})
    monkeypatch.setattr(status_api, "_history_gate", {})
    monkeypatch.setattr(status_api, "record_history", lambda pid: recorded.append(pid))
    userdata = {"printer_id": 1, "serial": "SERIAL_1", "model": "X1E"}

    def send(fields):
        msg = MagicMock()
        msg.payload = json.dumps({"print": fields}).encode()
        status_api.on_message(MagicMock(), userdata, msg)

    send({"gcode_state": "RUNNING", "gcode_file": "plate1.3mf", "mc_percent": 10})
    send({"gcode_state": "RUNNING", "gcode_file": "plate1.3mf", "mc_percent": 10})
    send({"gcode_state": "RUNNING", "gcode_file": "plate1.3mf", "mc_percent": 10})
    assert len(recorded) == 1

    # Progress change passes the gate immediately.
    send({"gcode_state": "RUNNING", "gcode_file": "plate1.3mf", "mc_percent": 11})
    assert len(recorded) == 2

    # State transition passes the gate immediately.
    send({"gcode_state": "FINISH", "gcode_file": "plate1.3mf", "mc_percent": 100})
    assert len(recorded) == 3


def test_status_printers_supports_etag_and_304_not_modified(monkeypatch):
    monkeypatch.setattr(
        status_api,
        "printer_configs",
        [{"id": 1, "name": "Alpha", "model": "P1S", "serial": "S1", "access_code": "A1"}],
    )
    monkeypatch.setattr(
        status_api,
        "printer_status",
        {1: {"connected": True, "print_status": "IDLE", "print_progress": 0, "last_updated": None}},
    )
    monkeypatch.setattr(status_api, "snapshot_worker", None)
    client = status_api.app.test_client()

    first = client.get("/api/status/printers")
    assert first.status_code == 200
    etag = first.headers.get("ETag")
    assert etag

    cached = client.get("/api/status/printers", headers={"If-None-Match": etag})
    assert cached.status_code == 304
    assert cached.data == b""

    # In-place state change invalidates the cached ETag immediately.
    status_api.printer_status[1]["print_status"] = "RUNNING"
    updated = client.get("/api/status/printers", headers={"If-None-Match": etag})
    assert updated.status_code == 200
    assert updated.headers.get("ETag") != etag
    assert updated.get_json()[0]["state"] == "printing"


def test_local_web_mode_serves_dashboard_and_blocks_sec_paths(monkeypatch):
    from scripts.security_audit import BLOCKED_PATHS

    monkeypatch.setenv("CLUE_PRINT_SERVE_WEB", "1")
    client = status_api.app.test_client()

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert b"text/html" in index_resp.content_type.encode("utf-8")
    assert index_resp.headers.get("Cache-Control") == "no-cache"

    js_resp = client.get("/app.js")
    assert js_resp.status_code == 200

    for blocked in BLOCKED_PATHS:
        resp = client.get(blocked)
        assert resp.status_code in (403, 404), f"{blocked} returned {resp.status_code}"

    assert client.post("/api/status/printers").status_code == 405
    assert client.post("/api/schedule").status_code == 405
    assert client.post("/api/farm/summary").status_code == 405
