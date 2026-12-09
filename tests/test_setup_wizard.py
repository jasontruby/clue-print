"""Unit and integration tests for the localhost-only guided setup wizard (Path B)."""

import json

import pytest

from app import setup_wizard


def _wizard_client(tmp_path, shutdown_callback=None):
    config_path = tmp_path / "printers.json"
    app = setup_wizard.create_wizard_app(config_path, shutdown_callback=shutdown_callback)
    token = app.config["WIZARD_CSRF_TOKEN"]
    return app.test_client(), config_path, {"X-Wizard-Token": token}


def test_wizard_home_renders_html_and_enforces_csrf_on_mutations(tmp_path):
    client, _path, headers = _wizard_client(tmp_path)

    page = client.get("/")
    assert page.status_code == 200
    assert b"Clue-Print Local Setup Wizard" in page.data

    # Missing CSRF token is rejected before touching disk.
    denied = client.post("/api/wizard/printers", json={"name": "Alpha"})
    assert denied.status_code == 403

    # Initial empty state works cleanly.
    state = client.get("/api/wizard/state").get_json()
    assert state["count"] == 0
    assert state["printers"] == []
    assert any(m["code"] == "P1S" for m in state["models"])
    assert headers["X-Wizard-Token"]


def test_wizard_crud_accepts_any_private_ip_and_never_echoes_secrets(tmp_path):
    client, config_path, headers = _wizard_client(tmp_path)

    # Add printer on 10.x private LAN (no hardcoded 192.168.1/2/6 restriction).
    created = client.post(
        "/api/wizard/printers",
        headers=headers,
        json={
            "name": "Printoit",
            "model": "p1s",
            "ip": "10.42.0.101",
            "location": "Rack A",
            "serial": "01P00A999999999",
            "access_code": "SECRET88",
        },
    )
    assert created.status_code == 201
    assert b"SECRET88" not in created.data
    assert b"01P00A999999999" not in created.data
    printer = created.get_json()["printer"]
    assert printer["id"] == 1
    assert printer["model"] == "P1S"
    assert printer["ip"] == "10.42.0.101"
    assert printer["location"] == "Rack A"
    assert printer["has_access_code"] is True
    assert printer["serial_hint"] == "••••9999"

    # Disk file contains the saved credentials cleanly.
    on_disk = json.loads(config_path.read_text(encoding="utf-8"))
    assert on_disk[0]["access_code"] == "SECRET88"
    assert on_disk[0]["serial"] == "01P00A999999999"

    # Update IP without re-entering access_code or serial preserves saved secrets.
    updated = client.put(
        "/api/wizard/printers/1",
        headers=headers,
        json={
            "name": "Printoit",
            "model": "P1S",
            "ip": "172.16.5.20",
            "location": "Rack B",
            "serial": "",
            "access_code": "",
        },
    )
    assert updated.status_code == 200
    assert b"SECRET88" not in updated.data
    on_disk = json.loads(config_path.read_text(encoding="utf-8"))
    assert on_disk[0]["ip"] == "172.16.5.20"
    assert on_disk[0]["access_code"] == "SECRET88"
    assert on_disk[0]["serial"] == "01P00A999999999"

    # Rotate access code explicitly.
    rotated = client.put(
        "/api/wizard/printers/1",
        headers=headers,
        json={
            "name": "Printoit",
            "model": "P1S",
            "ip": "172.16.5.20",
            "access_code": "NEWCODE9",
        },
    )
    assert rotated.status_code == 200
    assert b"NEWCODE9" not in rotated.data
    on_disk = json.loads(config_path.read_text(encoding="utf-8"))
    assert on_disk[0]["access_code"] == "NEWCODE9"

    # Delete printer.
    deleted = client.delete("/api/wizard/printers/1", headers=headers)
    assert deleted.status_code == 200
    assert deleted.get_json()["state"]["count"] == 0


@pytest.mark.parametrize("bad_payload,expected_fragment", [
    ({"name": "Freddie Printz Jr.", "model": "P1S", "ip": "10.0.0.10", "serial": "SER12345", "access_code": "12345678"}, "OPS-02"),
    ({"name": "BadIP", "model": "P1S", "ip": "192.0.2.101", "serial": "SER12345", "access_code": "12345678"}, "private LAN IPv4"),
    ({"name": "PublicIP", "model": "P1S", "ip": "8.8.8.8", "serial": "SER12345", "access_code": "12345678"}, "private LAN IPv4"),
    ({"name": "DummySec", "model": "P1S", "ip": "192.168.50.10", "serial": "DUMMY_01", "access_code": "12345678"}, "DUMMY"),
    ({"name": "SpaceCode", "model": "P1S", "ip": "192.168.50.10", "serial": "SER12345", "access_code": " 12345678 "}, "spaces"),
])
def test_wizard_rejects_invalid_or_retired_printers(tmp_path, bad_payload, expected_fragment):
    client, _path, headers = _wizard_client(tmp_path)
    resp = client.post("/api/wizard/printers", headers=headers, json=bad_payload)
    assert resp.status_code == 400
    assert expected_fragment in resp.get_json()["error"]


def test_wizard_clear_dummies_and_bulk_import(tmp_path):
    client, config_path, headers = _wizard_client(tmp_path)
    config_path.write_text(json.dumps([
        {"id": 1, "name": "Bedslam", "model": "P1S", "ip": "192.0.2.101", "serial": "DUMMY_SER_01", "access_code": "DUMMY001"},
        {"id": 2, "name": "RealOne", "model": "X1E", "ip": "192.168.50.2", "serial": "03W00A000001", "access_code": "REAL1234"},
    ]), encoding="utf-8")

    cleared = client.post("/api/wizard/clear-dummies", headers=headers, json={})
    assert cleared.status_code == 200
    assert cleared.get_json()["removed"] == 1
    assert cleared.get_json()["state"]["count"] == 1

    csv_text = (
        "Name,Model,IP,Serial,AccessCode,Location\n"
        "Alpha,P1S,10.42.0.10,01P00A000010,CODE1010,Shelf 1\n"
        "Beta,H2D,10.42.0.11,09H00A000011,CODE2020,Shelf 2\n"
    )
    preview = client.post("/api/wizard/bulk-import", headers=headers, json={"text": csv_text, "dry_run": True})
    assert preview.status_code == 200
    assert preview.get_json()["valid_count"] == 2
    assert preview.get_json()["imported"] is False
    assert b"CODE1010" not in preview.data

    imported = client.post("/api/wizard/bulk-import", headers=headers, json={"text": csv_text, "dry_run": False})
    assert imported.status_code == 200
    assert imported.get_json()["imported"] is True
    assert imported.get_json()["state"]["count"] == 3


def test_wizard_test_endpoint_uses_saved_credentials_and_discover_validates_subnet(tmp_path, monkeypatch):
    client, config_path, headers = _wizard_client(tmp_path)
    config_path.write_text(json.dumps([
        {"id": 1, "name": "RealOne", "model": "P1S", "ip": "10.42.0.50", "serial": "01P00A000050", "access_code": "SAVED999"},
    ]), encoding="utf-8")

    seen = {}

    def fake_test(ip, serial, access_code, model):
        seen.update({"ip": ip, "serial": serial, "access_code": access_code, "model": model})
        return {"ok": True, "code": "connected_reporting", "label": "Connected", "detail": "OK"}

    monkeypatch.setattr(setup_wizard, "test_printer_connection", fake_test)
    resp = client.post("/api/wizard/test", headers=headers, json={"printer_id": 1})
    assert resp.status_code == 200
    assert resp.get_json()["ok"] is True
    assert seen == {"ip": "10.42.0.50", "serial": "01P00A000050", "access_code": "SAVED999", "model": "P1S"}
    assert b"SAVED999" not in resp.data

    monkeypatch.setattr(setup_wizard, "discover", lambda subnet, source_ip=None, timeout=1.2: [
        ("10.42.0.50", ("tcp_open", "open")),
        ("10.42.0.51", ("tcp_open", "open")),
        ("10.42.0.52", ("timeout", "timed out")),
    ])
    bad_scan = client.post("/api/wizard/discover", headers=headers, json={"subnet": "192.0.2.0/24"})
    assert bad_scan.status_code == 400

    good_scan = client.post("/api/wizard/discover", headers=headers, json={"subnet": "10.42.0.0/24"})
    assert good_scan.status_code == 200
    candidates = good_scan.get_json()["candidates"]
    assert candidates == [
        {"ip": "10.42.0.50", "already_configured": True},
        {"ip": "10.42.0.51", "already_configured": False},
    ]


def test_wizard_finish_triggers_shutdown_callback(tmp_path):
    called = []
    client, _path, headers = _wizard_client(tmp_path, shutdown_callback=lambda: called.append(True))
    resp = client.post("/api/wizard/finish", headers=headers, json={})
    assert resp.status_code == 200
    assert resp.get_json()["closing"] is True
