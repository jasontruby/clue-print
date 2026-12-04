"""Integration tests for OPS-01 (uncapped fleet), OPS-02 (no retired), OPS-03 (offline handling)."""
import json
from pathlib import Path

import pytest

from app.status_serializer import sanitize_printer_status
from api import status_api
from tests.conftest import FLEET_SPEC


def test_example_printer_config_covers_the_full_fleet_with_canary_values():
    config_path = Path(__file__).parents[1] / "config" / "printers.example.json"
    printers = json.loads(config_path.read_text(encoding="utf-8"))

    assert printers
    assert len({printer["id"] for printer in printers}) == len(printers)
    assert {printer["model"] for printer in printers} == {
        "P1S", "X1E", "H2D", "H2C", "X2D"
    }
    assert all(printer["ip"].startswith("192.0.2.") for printer in printers)
    assert all(printer["serial"].startswith("DUMMY_SER_") for printer in printers)
    assert all(printer["access_code"].startswith("DUMMY") for printer in printers)
    names = [printer["name"] for printer in printers]
    assert len({name.lower() for name in names}) == len(names)
    assert all(name.isascii() and name.isalnum() and len(name) <= 12 for name in names)


def test_fleet_scale_and_status_counts(mock_fleet):
    sanitized = [sanitize_printer_status(p) for p in mock_fleet]
    total = sum(count for _, _, count, _ in FLEET_SPEC)
    down = sum(down_count for _, _, _, down_count in FLEET_SPEC)

    assert len(sanitized) == total
    assert sum(1 for p in sanitized if p["online"]) == total - down
    assert sum(1 for p in sanitized if not p["online"]) == down
    assert all(p["name"] != "Freddie Printz Jr." for p in sanitized)


def test_no_canary_credentials_in_full_fleet_payload(mock_fleet):
    payload_str = str([sanitize_printer_status(p) for p in mock_fleet])
    assert "DUMMY_SER_" not in payload_str
    assert "DUMMY0" not in payload_str


def _write_fleet(tmp_path, count):
    config = tmp_path / "printers.json"
    config.write_text(json.dumps([
        {"id": i, "name": f"P{i}", "model": "P1S", "ip": f"192.0.2.{i % 250 + 1}",
         "serial": f"DUMMY_SER_{i:06d}", "access_code": f"DUMMY{i:03d}"}
        for i in range(1, count + 1)
    ]), encoding="utf-8")
    return config


def test_printer_pool_is_uncapped_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(status_api, "CONFIG_FILE", str(_write_fleet(tmp_path, 500)))
    for value in (None, "unlimited", "0"):
        if value is None:
            monkeypatch.delenv("MAX_PRINTERS", raising=False)
        else:
            monkeypatch.setenv("MAX_PRINTERS", value)
        assert len(status_api.load_config()) == 500


def test_explicit_printer_cap_is_still_enforced(tmp_path, monkeypatch):
    monkeypatch.setattr(status_api, "CONFIG_FILE", str(_write_fleet(tmp_path, 5)))
    monkeypatch.setenv("MAX_PRINTERS", "4")
    with pytest.raises(ValueError):
        status_api.load_config()
