"""Integration tests for OPS-01 (29 printers), OPS-02 (no retired), OPS-03 (offline handling)."""
from app.status_serializer import sanitize_printer_status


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
