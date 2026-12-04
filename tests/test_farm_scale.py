"""Integration tests for OPS-01 (29 printers), OPS-02 (no retired), OPS-03 (offline handling)."""
import json
from pathlib import Path

from app.status_serializer import sanitize_printer_status


def test_example_printer_config_covers_the_full_fleet_with_canary_values():
    config_path = Path(__file__).parents[1] / "config" / "printers.example.json"
    printers = json.loads(config_path.read_text(encoding="utf-8"))

    assert len(printers) == 29
    assert {printer["model"] for printer in printers} == {
        "P1S", "X1E", "H2D", "H2C", "X2D"
    }
    assert all(printer["ip"].startswith("192.0.2.") for printer in printers)
    assert all(printer["serial"].startswith("DUMMY_SER_") for printer in printers)
    assert all(printer["access_code"].startswith("DUMMY") for printer in printers)
    names = [printer["name"] for printer in printers]
    assert len({name.lower() for name in names}) == len(names)
    assert all(name.isascii() and name.isalnum() and len(name) <= 12 for name in names)


def test_fleet_scale_and_status_counts(mock_29_printers):
    sanitized = [sanitize_printer_status(p) for p in mock_29_printers]

    assert len(sanitized) == 29
    assert sum(1 for p in sanitized if p["online"]) == 24
    assert sum(1 for p in sanitized if not p["online"]) == 5
    assert all(p["name"] != "Freddie Printz Jr." for p in sanitized)


def test_no_canary_credentials_in_full_fleet_payload(mock_29_printers):
    payload_str = str([sanitize_printer_status(p) for p in mock_29_printers])
    assert "DUMMY_SER_" not in payload_str
    assert "DUMMY0" not in payload_str
