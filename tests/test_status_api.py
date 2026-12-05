import csv
import io
import json
import logging
import socket
import threading
import urllib.error
from unittest.mock import MagicMock

from waitress.adjustments import Adjustments

from app import camera_control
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
        events.append("api-started")
        serve_calls.append((wsgi_app, kwargs))

    def forbid_dev_server(**kwargs):
        raise AssertionError("Werkzeug development server app.run must not be used")

    monkeypatch.setattr(status_api, "load_config", lambda: [])
    monkeypatch.setattr(
        status_api, "install_log_redaction", lambda printers: events.append("redacted")
    )
    fake_history = MagicMock()
    fake_history.start.return_value = True
    monkeypatch.setattr(status_api, "HistoryStore", lambda **kwargs: fake_history)
    monkeypatch.setattr(status_api, "reconcile_camera_service", lambda printers: None)
    monkeypatch.setattr(status_api, "Thread", BackgroundThread)
    monkeypatch.setattr(status_api, "serve", fake_serve)
    monkeypatch.setattr(status_api.app, "run", forbid_dev_server)

    status_api.main()

    assert events[0] == "redacted"
    assert events[1] == (
        "thread-created",
        status_api.connect_configured_printers,
        "mqtt-connect",
        True,
    )
    assert events[2:] == ["mqtt-thread-started", "api-started"]
    assert len(serve_calls) == 1
    wsgi_app, serve_kwargs = serve_calls[0]
    assert wsgi_app is status_api.app
    assert serve_kwargs["host"] == "127.0.0.1"
    assert serve_kwargs["port"] == 5001
    assert serve_kwargs["threads"] == status_api.SERVER_THREADS
    assert serve_kwargs["threads"] >= 2
    assert serve_kwargs["expose_tracebacks"] is False
    assert serve_kwargs["ident"] is None

    adj = Adjustments(**serve_kwargs)
    assert len(adj.listen) == 1
    family, socktype, _, sockaddr = adj.listen[0]
    assert family == socket.AF_INET
    assert socktype == socket.SOCK_STREAM
    assert sockaddr == ("127.0.0.1", 5001)


def test_initialize_redacts_waitress_loggers(monkeypatch):
    waitress_logger = logging.getLogger("waitress")
    queue_logger = logging.getLogger("waitress.queue")
    monkeypatch.setattr(waitress_logger, "filters", list(waitress_logger.filters))
    monkeypatch.setattr(queue_logger, "filters", list(queue_logger.filters))
    monkeypatch.setattr(status_api, "printer_configs", list(status_api.printer_configs))
    monkeypatch.setattr(status_api, "history_store", status_api.history_store)
    monkeypatch.setattr(status_api, "install_log_redaction", lambda printers: None)
    monkeypatch.setattr(
        status_api,
        "load_config",
        lambda: [{
            "id": 1,
            "name": "Canary",
            "model": "P1S",
            "ip": "192.168.1.10",
            "access_code": "WAITRESS_SECRET_CODE",
            "serial": "WAITRESS_SECRET_SERIAL",
        }],
    )
    fake_history = MagicMock()
    fake_history.start.return_value = True
    monkeypatch.setattr(status_api, "HistoryStore", lambda **kwargs: fake_history)
    monkeypatch.setattr(status_api, "reconcile_camera_service", lambda printers: None)

    status_api.initialize_status_api()

    for target_logger in (waitress_logger, queue_logger):
        record = logging.LogRecord(
            name=target_logger.name,
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg=(
                "Error for WAITRESS_SECRET_CODE on "
                "device/WAITRESS_SECRET_SERIAL/report "
                "rtspx://bblp:WAITRESS_SECRET_CODE@192.168.1.10:322/live"
            ),
            args=(),
            exc_info=None,
        )
        assert target_logger.filter(record)
        assert "WAITRESS_SECRET_CODE" not in record.msg
        assert "WAITRESS_SECRET_SERIAL" not in record.msg
        assert "rtspx://" not in record.msg
        assert "[REDACTED]" in record.msg
        assert "[REDACTED_STREAM]" in record.msg


def test_camera_state_and_printer_flags_track_persisted_state(monkeypatch, tmp_path):
    state_file = tmp_path / "camera_state.json"
    monkeypatch.setenv("CAMERA_STATE_PATH", str(state_file))
    monkeypatch.setattr(
        status_api,
        "printer_configs",
        [
            {"id": 1, "name": "Bedslam", "model": "P1S", "access_code": "A1", "serial": "S1"},
            {"id": 11, "name": "MachoMesh", "model": "X1E", "access_code": "A11", "serial": "S11"},
        ],
    )
    monkeypatch.setattr(status_api, "printer_status", {})
    client = status_api.app.test_client()

    # Default OFF
    state_resp = client.get("/api/status/camera/state")
    assert state_resp.status_code == 200
    assert state_resp.get_json() == {
        "enabled": False,
        "updated_at": None,
        "supported_count": 1,
        "unsupported_models": ["P1S"],
    }
    assert client.post("/api/status/camera/state").status_code == 405

    printers = client.get("/api/status/printers").get_json()
    assert printers[0]["camera_supported"] is False
    assert printers[0]["camera_enabled"] is False
    assert printers[1]["camera_supported"] is True
    assert printers[1]["camera_enabled"] is False

    # Enable via host CLI helper -> reflected immediately without restart
    camera_control.set_cameras_enabled(True, reason="Approved", state_path=state_file)
    state_on = client.get("/api/status/camera/state").get_json()
    assert state_on["enabled"] is True
    assert state_on["updated_at"] is not None

    printers_on = client.get("/api/status/printers").get_json()
    assert printers_on[0]["camera_supported"] is False
    assert printers_on[0]["camera_enabled"] is False
    assert printers_on[1]["camera_supported"] is True
    assert printers_on[1]["camera_enabled"] is True


def test_camera_snapshot_enforces_disabled_unsupported_proxy_and_concurrency(
    monkeypatch, tmp_path
):
    state_file = tmp_path / "camera_state.json"
    monkeypatch.setenv("CAMERA_STATE_PATH", str(state_file))
    monkeypatch.setattr(
        status_api,
        "printer_configs",
        [
            {"id": 1, "name": "Bedslam", "model": "P1S", "access_code": "A1", "serial": "S1"},
            {"id": 11, "name": "MachoMesh", "model": "X1E", "access_code": "A11", "serial": "S11"},
        ],
    )
    client = status_api.app.test_client()

    # Disabled -> 403 without touching upstream go2rtc
    def forbid_fetch(_printer_id):
        raise AssertionError("go2rtc must not be called when cameras are disabled")

    monkeypatch.setattr(status_api, "_fetch_camera_snapshot", forbid_fetch)
    disabled_resp = client.get("/api/status/printers/11/camera/snapshot")
    assert disabled_resp.status_code == 403

    # Enable cameras
    camera_control.set_cameras_enabled(True, state_path=state_file)

    # Unsupported P1S and unknown printer -> 404 without touching upstream
    assert client.get("/api/status/printers/1/camera/snapshot").status_code == 404
    assert client.get("/api/status/printers/999/camera/snapshot").status_code == 404

    # Valid JPEG response
    monkeypatch.setattr(status_api, "_fetch_camera_snapshot", lambda pid: b"\xff\xd8\xff\xd9")
    ok_resp = client.get("/api/status/printers/11/camera/snapshot")
    assert ok_resp.status_code == 200
    assert ok_resp.mimetype == "image/jpeg"
    assert ok_resp.data == b"\xff\xd8\xff\xd9"
    assert ok_resp.headers["Cache-Control"] == "no-store"
    assert ok_resp.headers["X-Content-Type-Options"] == "nosniff"

    # Upstream failure -> sanitized 503 with zero secret/URL leakage
    def failing_fetch(_pid):
        raise urllib.error.URLError("http://127.0.0.1:1984 A11 rtspx://secret")

    monkeypatch.setattr(status_api, "_fetch_camera_snapshot", failing_fetch)
    err_resp = client.get("/api/status/printers/11/camera/snapshot")
    assert err_resp.status_code == 503
    err_body = err_resp.get_json()
    assert err_body == {"error": "Camera feed is currently unavailable"}
    assert "A11" not in json.dumps(err_body)
    assert "1984" not in json.dumps(err_body)

    # Semaphore saturation -> fast 503 without starving Waitress threads
    busy_sem = threading.BoundedSemaphore(1)
    busy_sem.acquire()
    monkeypatch.setattr(status_api, "CAMERA_SNAPSHOT_SEMAPHORE", busy_sem)
    monkeypatch.setattr(status_api, "CAMERA_SNAPSHOT_ACQUIRE_TIMEOUT", 0.01)
    busy_resp = client.get("/api/status/printers/11/camera/snapshot")
    assert busy_resp.status_code == 503
    busy_sem.release()


def test_fetch_camera_snapshot_validates_content_type_and_size(monkeypatch):
    class FakeResponse:
        def __init__(self, payload, content_type="image/jpeg", status=200):
            self._payload = payload
            self.headers = {"Content-Type": content_type}
            self.status = status

        def read(self, size=-1):
            return self._payload[:size] if size >= 0 else self._payload

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(
        status_api.urllib.request,
        "urlopen",
        lambda url, timeout: FakeResponse(b"\xff\xd8jpeg", "image/jpeg; charset=binary"),
    )
    assert status_api._fetch_camera_snapshot(11) == b"\xff\xd8jpeg"

    monkeypatch.setattr(
        status_api.urllib.request,
        "urlopen",
        lambda url, timeout: FakeResponse(b"<html>bad</html>", "text/html"),
    )
    try:
        status_api._fetch_camera_snapshot(11)
    except ValueError as err:
        assert "content type" in str(err)
    else:
        raise AssertionError("Expected ValueError for non-JPEG content type")

    monkeypatch.setattr(status_api, "CAMERA_SNAPSHOT_MAX_BYTES", 8)
    monkeypatch.setattr(
        status_api.urllib.request,
        "urlopen",
        lambda url, timeout: FakeResponse(b"0123456789", "image/jpeg"),
    )
    try:
        status_api._fetch_camera_snapshot(11)
    except ValueError as err:
        assert "size" in str(err)
    else:
        raise AssertionError("Expected ValueError for oversized payload")
