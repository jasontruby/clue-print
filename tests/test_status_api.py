import json
from unittest.mock import MagicMock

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


def test_mqtt_connect_callback_requests_full_status_only_for_p1s(monkeypatch):
    monkeypatch.setattr(status_api, "printer_status", {})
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


def test_main_starts_status_server_without_waiting_for_mqtt_connections(monkeypatch):
    events = []

    class BackgroundThread:
        def __init__(self, target, name, daemon):
            events.append(("thread-created", target, name, daemon))

        def start(self):
            events.append("mqtt-thread-started")

    monkeypatch.setattr(status_api, "load_config", lambda: [])
    monkeypatch.setattr(
        status_api, "install_log_redaction", lambda printers: events.append("redacted")
    )
    monkeypatch.setattr(status_api, "Thread", BackgroundThread)
    monkeypatch.setattr(status_api.app, "run", lambda **kwargs: events.append("api-started"))

    status_api.main()

    assert events[0] == "redacted"
    assert events[1][0] == "thread-created"
    assert events[2:] == ["mqtt-thread-started", "api-started"]
