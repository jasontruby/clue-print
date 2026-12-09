"""Unit tests for SEC-01 (P1S pushall) and SEC-02 (redaction & allowlist)."""
import json
import logging
from unittest.mock import MagicMock

import pytest

from app.log_sanitizer import SecretRedactingFilter
from app.mqtt_pushall import request_p1s_full_status
from app.status_serializer import sanitize_printer_status


def test_pushall_publishes_only_for_p1s():
    client = MagicMock()
    client.publish.return_value.rc = 0
    sent = request_p1s_full_status(client, serial="DUMMY_P1S_001", model="P1S")

    assert sent is True
    client.publish.assert_called_once()
    topic, payload = client.publish.call_args[0][:2]
    assert topic == "device/DUMMY_P1S_001/request"
    assert json.loads(payload)["pushing"]["command"] == "pushall"


def test_pushall_surfaces_a_failed_queue_without_retrying():
    client = MagicMock()
    client.publish.return_value.rc = 4
    with pytest.raises(RuntimeError, match="could not be queued"):
        request_p1s_full_status(client, serial="DUMMY_P1S_001", model=" p1s ")
    client.publish.assert_called_once()


def test_pushall_blocked_for_non_p1s_models():
    for model in ("X1E", "H2D", "H2C", "X2D"):
        client = MagicMock()
        sent = request_p1s_full_status(client, serial="DUMMY_OTHER_001", model=model)
        assert sent is False
        client.publish.assert_not_called()


def test_log_filter_redacts_secrets_rtsp_and_mqtt_topics():
    redactor = SecretRedactingFilter(["CANARY_CODE_99", "CANARY_SERIAL_88"])
    record = logging.LogRecord(
        name="test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="Failed rtspx://bblp:CANARY_CODE_99@192.168.6.11:322/live on device/CANARY_SERIAL_88/report",
        args=(),
        exc_info=None,
    )
    redactor.filter(record)

    assert "CANARY_CODE_99" not in record.msg
    assert "CANARY_SERIAL_88" not in record.msg
    assert "[REDACTED_STREAM]" in record.msg
    assert "rtspx://" not in record.msg
    assert "device/[REDACTED]/report" in record.msg


def test_status_serializer_drops_all_sensitive_fields():
    raw = {
        "id": "p1",
        "name": "Printoit",
        "model": "P1S",
        "online": True,
        "state": "printing",
        "progress_pct": 62,
        "access_code": "CANARY_CODE_99",
        "serial": "CANARY_SERIAL_88",
        "rtsp_url": "rtspx://bblp:CANARY_CODE_99@192.168.6.11:322/streaming/live/1",
    }
    safe = sanitize_printer_status(raw)

    assert safe["name"] == "Printoit"
    assert safe["progress_pct"] == 62
    assert "access_code" not in safe
    assert "serial" not in safe
    assert "rtsp_url" not in safe


def test_status_serializer_redacts_secrets_from_public_text_fields():
    safe = sanitize_printer_status(
        {
            "name": "Printer CANARY_CODE",
            "job_name": "rtspx://bblp:CANARY_CODE@192.168.6.10:322/live",
            "ams_slots": [{"name": "PLA CANARY_CODE"}],
        },
        secrets=("CANARY_CODE", "CANARY_SERIAL"),
    )

    assert "CANARY_CODE" not in str(safe)
    assert "CANARY_SERIAL" not in str(safe)
    assert safe["name"] == "Printer [REDACTED]"
    assert safe["job_name"] == "[REDACTED_STREAM]"
    assert safe["ams_slots"] == [{"name": "PLA [REDACTED]"}]
