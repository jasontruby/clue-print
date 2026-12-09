import json
import socket
import ssl
from unittest.mock import MagicMock

import pytest

from app import printer_diagnostics as diagnostics
from app.printer_config import model_profile, read_printer_config


def config_file(tmp_path, **overrides):
    printer = {
        "id": 1, "name": "Printer", "model": " p1s ",
        "ip": "192.168.6.10", "serial": "CANARY_SERIAL", "access_code": "CANARY_CODE",
    }
    printer.update(overrides)
    path = tmp_path / "printers.json"
    path.write_text(json.dumps([printer]), encoding="utf-8")
    return path


def test_offline_checks_are_read_only_and_never_echo_secrets(tmp_path, monkeypatch, capsys):
    path = config_file(tmp_path)
    before = path.read_bytes()
    connect = MagicMock(side_effect=AssertionError("Offline check attempted network I/O"))
    monkeypatch.setattr(diagnostics.socket, "create_connection", connect)
    assert diagnostics.main(["check", "--config", str(path)]) == 0
    assert path.read_bytes() == before
    connect.assert_not_called()
    output = capsys.readouterr().out
    assert "P1S" in output
    assert "Offline check only" in output
    assert "CANARY" not in output
    assert model_profile("new model")[0] == "generic"


def test_unknown_models_are_not_case_transformed_before_secret_redaction(tmp_path):
    path = config_file(tmp_path, model="canary_secret", serial="canary_secret")
    assert read_printer_config(path)[0]["model"] == "canary_secret"


@pytest.mark.parametrize("ip", [
    "192.168.1.0", "192.168.6.255", "10.0.0.0", "10.42.0.255", "192.0.2.1",
    "127.0.0.1", "8.8.8.8", "169.254.1.10", "printer.local", "::1", "192.168.6.10:8883",
])
def test_probe_rejects_nonapproved_targets_before_network_io(ip, monkeypatch):
    connect = MagicMock()
    monkeypatch.setattr(diagnostics.socket, "create_connection", connect)
    with pytest.raises(ValueError):
        diagnostics.probe(ip, "192.168.2.10")
    connect.assert_not_called()


@pytest.mark.parametrize("ip", ["10.42.0.101", "172.16.5.20", "192.168.50.15", "192.168.6.10"])
def test_probe_accepts_any_private_rfc1918_lan_host(ip):
    assert diagnostics.approved_target(ip) == ip


@pytest.mark.parametrize("source", ["192.168.2.0", "192.168.2.255", "192.0.2.10", "8.8.8.8", "host.local"])
def test_probe_rejects_nonapproved_source_before_network_io(source, monkeypatch):
    connect = MagicMock()
    monkeypatch.setattr(diagnostics.socket, "create_connection", connect)
    with pytest.raises(ValueError):
        diagnostics.probe("192.168.6.10", source)
    connect.assert_not_called()


@pytest.mark.parametrize("timeout", [0, -1, 6, float("inf"), float("nan")])
def test_probe_rejects_unbounded_timeouts(timeout, monkeypatch):
    connect = MagicMock()
    monkeypatch.setattr(diagnostics.socket, "create_connection", connect)
    with pytest.raises(ValueError):
        diagnostics.probe("192.168.6.10", "192.168.2.10", timeout)
    connect.assert_not_called()


@pytest.mark.parametrize("error,code", [
    (socket.timeout("CANARY_SERIAL"), "timeout"),
    (ConnectionRefusedError("CANARY_CODE"), "refused"),
    (OSError("CANARY_CODE"), "network_error"),
])
def test_probe_classifies_failures_without_echoing_exception_text(monkeypatch, error, code):
    connect = MagicMock(side_effect=error)
    monkeypatch.setattr(diagnostics.socket, "create_connection", connect)
    result = diagnostics.probe("192.168.6.10", "192.168.2.10", 1)
    assert result[0] == code
    assert "CANARY" not in str(result)
    connect.assert_called_once_with(
        ("192.168.6.10", 8883), timeout=1, source_address=("192.168.2.10", 0),
    )


def test_tls_probe_is_separate_from_tcp_discovery_and_never_sends_credentials(monkeypatch):
    connection = MagicMock()
    monkeypatch.setattr(diagnostics.socket, "create_connection", MagicMock(return_value=connection))
    context = MagicMock()
    create_context = MagicMock(return_value=context)
    monkeypatch.setattr(diagnostics.ssl, "SSLContext", create_context)
    assert diagnostics.probe("192.168.6.10", "192.168.2.10")[0] == "tcp_open"
    create_context.assert_not_called()
    assert diagnostics.probe("192.168.6.10", "192.168.2.10", tls=True)[0] == "tls_ok"
    assert context.verify_mode == ssl.CERT_NONE
    assert context.check_hostname is False
    connection.__enter__.return_value.send.assert_not_called()
    context.wrap_socket.side_effect = ssl.SSLError("CANARY_CODE")
    code, message = diagnostics.probe("192.168.6.10", "192.168.2.10", tls=True)
    assert code == "tls_failed"
    assert "CANARY" not in message


def test_discovery_is_explicit_and_limited_to_one_private_slash24_subnet(monkeypatch):
    probe = MagicMock(return_value=("refused", "Closed"))
    monkeypatch.setattr(diagnostics, "probe", probe)
    for subnet in ("192.168.0.0/16", "192.0.2.0/24", "8.8.8.0/24", "192.168.6.0/23", "192.168.6.10/32"):
        with pytest.raises(ValueError):
            diagnostics.discover(subnet, "192.168.2.10")
    probe.assert_not_called()
    results = diagnostics.discover("10.42.0.0/24", "10.42.0.1")
    assert len(results) == 254
    assert {call.args[0] for call in probe.call_args_list} == {
        f"10.42.0.{index}" for index in range(1, 255)
    }
    assert all(call.args[1] == "10.42.0.1" and not call.kwargs for call in probe.call_args_list)


def test_invalid_config_blocks_all_probes_and_reports_record_positions(tmp_path, monkeypatch, capsys):
    path = config_file(tmp_path, serial="DUMMY_SECRET", name="Freddie Printz Jr.")
    printers = json.loads(path.read_text())
    printers.append({**printers[0], "id": 2})
    path.write_text(json.dumps(printers), encoding="utf-8")
    probe = MagicMock()
    monkeypatch.setattr(diagnostics, "probe", probe)
    assert diagnostics.main([
        "check", "--config", str(path), "--probe", "--source-ip", "192.168.2.10",
    ]) == 1
    probe.assert_not_called()
    output = capsys.readouterr().out
    assert "duplicates record 1" in output
    assert "Retired hardware" in output
    assert "DUMMY_SECRET" not in output
    assert "CANARY_CODE" not in output


@pytest.mark.parametrize("overrides", [
    {"id": True}, {"id": 1.5}, {"id": 0}, {"id": -1}, {"id": "CANARY_SECRET"},
    {"serial": 123}, {"access_code": ""},
])
def test_loader_errors_are_actionable_without_echoing_values(tmp_path, overrides):
    path = config_file(tmp_path, **overrides)
    with pytest.raises(ValueError) as caught:
        read_printer_config(path)
    assert "Record 1:" in str(caught.value)
    assert "CANARY" not in str(caught.value)


def test_probe_selection_continues_after_an_offline_printer(tmp_path, monkeypatch, capsys):
    path = config_file(tmp_path)
    printers = json.loads(path.read_text())
    printers.append({**printers[0], "id": 2, "ip": "192.168.1.11", "serial": "OTHER_SERIAL"})
    path.write_text(json.dumps({"printers": printers}), encoding="utf-8")

    def probe(ip, source_ip, timeout, *, tls):
        return ("timeout", "Timed out") if ip.endswith(".10") else ("tls_ok", "TLS OK")

    monkeypatch.setattr(diagnostics, "probe", probe)
    args = ["check", "--config", str(path), "--probe", "--source-ip", "192.168.2.10"]
    assert diagnostics.main(args) == 1
    assert "Printer 2: tls_ok" in capsys.readouterr().out
    assert diagnostics.main(args + ["--printer-id", "2"]) == 0
    assert diagnostics.main(args + ["--printer-id", "99"]) == 2


def test_invalid_subnet_and_malformed_json_fail_safely(tmp_path, capsys):
    path = tmp_path / "private.json"
    path.write_text('["CANARY_SECRET"', encoding="utf-8")
    assert diagnostics.main(["check", "--config", str(path)]) == 2
    assert "CANARY_SECRET" not in capsys.readouterr().out
    assert diagnostics.main(["discover", "--subnet", "192.0.2.0/24"]) == 2
    assert "private /24" in capsys.readouterr().out


def test_discovery_distinguishes_candidates_from_errors(monkeypatch, capsys):
    monkeypatch.setattr(diagnostics, "discover", lambda *args: [
        ("192.168.6.10", ("tcp_open", "Open")),
        ("192.168.6.11", ("network_error", "Network error")),
    ])
    assert diagnostics.main([
        "discover", "--subnet", "192.168.6.0/24", "--source-ip", "192.168.2.10",
    ]) == 1
    output = capsys.readouterr().out
    assert "Candidate 192.168.6.10" in output
    assert "discovery was incomplete" in output
