"""Unit tests for SEC-01 (P1S pushall) and SEC-02 (redaction & allowlist)."""
import json
import logging
import subprocess
import urllib.error
import urllib.request
from unittest.mock import MagicMock

from app.log_sanitizer import SecretRedactingFilter
from app.mqtt_pushall import request_p1s_full_status
from app.status_serializer import sanitize_printer_status
from scripts import security_audit


def test_pushall_publishes_only_for_p1s():
    client = MagicMock()
    sent = request_p1s_full_status(client, serial="DUMMY_P1S_001", model="P1S")

    assert sent is True
    client.publish.assert_called_once()
    topic, payload = client.publish.call_args[0][:2]
    assert topic == "device/DUMMY_P1S_001/request"
    assert json.loads(payload)["pushing"]["command"] == "pushall"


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
        "camera_supported": False,
        "camera_enabled": False,
        "access_code": "CANARY_CODE_99",
        "serial": "CANARY_SERIAL_88",
        "rtsp_url": "rtspx://bblp:CANARY_CODE_99@192.168.6.11:322/streaming/live/1",
    }
    safe = sanitize_printer_status(raw)

    assert safe["name"] == "Printoit"
    assert safe["progress_pct"] == 62
    assert safe["camera_supported"] is False
    assert safe["camera_enabled"] is False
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


def _completed(args, returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(
        args=args, returncode=returncode, stdout=stdout, stderr=stderr
    )


def test_security_audit_detects_canaries_in_docker_and_child_logs_without_echoing():
    canaries = ["CANARY_CODE_99", "CANARY_SERIAL_88", "rtspx://"]

    for leak_target in ("docker-logs", "supervisor-log", "nginx-log"):
        def fake_run(cmd, **_kwargs):
            if cmd[:2] == ["docker", "logs"]:
                body = "leaked CANARY_CODE_99" if leak_target == "docker-logs" else "clean"
                return _completed(cmd, stdout=body)
            if "/var/log/supervisor/*.log" in cmd[-1]:
                body = (
                    "status-api: CANARY_SERIAL_88"
                    if leak_target == "supervisor-log"
                    else ""
                )
                return _completed(cmd, stdout=body)
            if "/var/log/nginx/*.log" in cmd[-1]:
                body = (
                    "GET rtspx://bblp:CANARY_CODE_99@192.168.6.11:322/live"
                    if leak_target == "nginx-log"
                    else ""
                )
                return _completed(cmd, stdout=body)
            raise AssertionError(f"Unexpected command: {cmd}")

        failures = security_audit.check_container_logs(
            canaries, container_name="clue-print", run_cmd=fake_run
        )

        assert len(failures) == 1
        assert "SEC-02: Canary secret leaked" in failures[0]
        if leak_target == "docker-logs":
            assert "container logs" in failures[0]
        elif leak_target == "supervisor-log":
            assert "/var/log/supervisor/*.log" in failures[0]
        else:
            assert "/var/log/nginx/*.log" in failures[0]
        for canary in canaries:
            assert canary not in failures[0]


def test_security_audit_tolerates_clean_or_empty_child_log_globs():
    canaries = ["CANARY_CODE_99", "CANARY_SERIAL_88", "rtspx://"]

    def fake_run(cmd, **_kwargs):
        return _completed(cmd, returncode=0, stdout="", stderr="")

    failures = security_audit.check_container_logs(
        canaries, container_name="clue-print", run_cmd=fake_run
    )

    assert failures == []


def test_security_audit_fails_closed_on_docker_logs_and_exec_errors():
    canaries = ["CANARY_CODE_99", "CANARY_SERIAL_88", "rtspx://"]

    def failing_exit_run(cmd, **_kwargs):
        return _completed(
            cmd,
            returncode=1,
            stdout="",
            stderr="secret CANARY_CODE_99 in stderr must not echo",
        )

    failures = security_audit.check_container_logs(
        canaries, container_name="clue-print", run_cmd=failing_exit_run
    )

    assert len(failures) == 3
    assert any("docker logs" in msg for msg in failures)
    assert any("/var/log/supervisor/*.log" in msg for msg in failures)
    assert any("/var/log/nginx/*.log" in msg for msg in failures)
    for msg in failures:
        assert "CANARY_CODE_99" not in msg

    def raising_run(cmd, **_kwargs):
        raise OSError("docker binary unavailable")

    os_failures = security_audit.check_container_logs(
        canaries, container_name="clue-print", run_cmd=raising_run
    )
    assert len(os_failures) == 3
    assert all("OSError" in msg for msg in os_failures)


def test_security_audit_non_root_uid_check():
    assert (
        security_audit.check_non_root_user(
            container_name="clue-print",
            run_cmd=lambda cmd, **_kw: _completed(cmd, stdout="1000\n"),
        )
        == []
    )

    root_failures = security_audit.check_non_root_user(
        container_name="clue-print",
        run_cmd=lambda cmd, **_kw: _completed(cmd, stdout="0\n"),
    )
    assert len(root_failures) == 1
    assert "root" in root_failures[0].lower()

    bad_uid_failures = security_audit.check_non_root_user(
        container_name="clue-print",
        run_cmd=lambda cmd, **_kw: _completed(cmd, stdout="not-a-uid\n"),
    )
    assert len(bad_uid_failures) == 1
    assert "non-numeric" in bad_uid_failures[0]

    exec_err_failures = security_audit.check_non_root_user(
        container_name="clue-print",
        run_cmd=lambda cmd, **_kw: _completed(cmd, returncode=125),
    )
    assert len(exec_err_failures) == 1
    assert "125" in exec_err_failures[0]


def test_security_audit_main_cli_exit_codes_and_output(monkeypatch, capsys):
    monkeypatch.setattr(security_audit, "run_audit", lambda: [])
    assert security_audit.main() == 0
    assert "PASS:" in capsys.readouterr().out

    monkeypatch.setattr(security_audit, "run_audit", lambda: ["SEC-02: test failure"])
    assert security_audit.main() == 1
    out = capsys.readouterr().out
    assert "SECURITY AUDIT FAILED:" in out
    assert "SEC-02: test failure" in out


def test_security_audit_child_log_shell_command_handles_present_and_missing_globs(tmp_path):
    (tmp_path / "app.log").write_text("line1\n", encoding="utf-8")
    (tmp_path / "empty.log").write_text("", encoding="utf-8")

    present = subprocess.run(
        ["sh", "-c", security_audit._child_log_shell_command(f"{tmp_path}/*.log")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert present.returncode == 0
    assert "line1" in present.stdout

    missing = subprocess.run(
        [
            "sh",
            "-c",
            security_audit._child_log_shell_command(f"{tmp_path}/missing/*.log"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing.returncode == 0
    assert missing.stdout == ""


def test_security_audit_camera_default_off_checks():
    class FakeResp:
        def __init__(self, status, body):
            self.status = status
            self._body = body

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def passing_opener(req, timeout=3):
        if isinstance(req, urllib.request.Request):
            assert req.get_method() == "POST"
            raise urllib.error.HTTPError(req.full_url, 405, "Method Not Allowed", {}, None)
        if req.endswith("/api/status/camera/state"):
            return FakeResp(200, b'{"enabled": false, "supported_count": 19}')
        if req.endswith("/api/status/printers/11/camera/snapshot"):
            raise urllib.error.HTTPError(req, 403, "Forbidden", {}, None)
        raise AssertionError(f"Unexpected URL: {req}")

    body, failures = security_audit.check_camera_default_off(opener=passing_opener)
    assert failures == []
    assert '"enabled": false' in body

    def failing_opener(req, timeout=3):
        if isinstance(req, urllib.request.Request):
            return FakeResp(200, b'{"enabled": true}')
        if req.endswith("/api/status/camera/state"):
            return FakeResp(200, b'{"enabled": true}')
        if req.endswith("/api/status/printers/11/camera/snapshot"):
            return FakeResp(200, b"\xff\xd8")
        raise AssertionError(f"Unexpected URL: {req}")

    _, bad_failures = security_audit.check_camera_default_off(opener=failing_opener)
    assert len(bad_failures) == 3
    assert any("enabled=false" in msg for msg in bad_failures)
    assert any("snapshot" in msg for msg in bad_failures)
    assert any("POST /api/status/camera/state" in msg for msg in bad_failures)
