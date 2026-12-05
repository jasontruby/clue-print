"""Unit tests for host-CLI camera control and log-redacting go2rtc runner."""
import io
import json
import stat
import subprocess

import pytest

from app import camera_control, go2rtc_runner


def test_is_camera_supported_excludes_p1s_and_unknown_models():
    for supported in ("X1C", "X1E", "H2D", "H2C", "X2D", " x1e ", "h2d"):
        assert camera_control.is_camera_supported(supported) is True

    for unsupported in ("P1S", "p1s", "P1P", "A1", "", "   ", None, 123):
        assert camera_control.is_camera_supported(unsupported) is False


def test_stream_name_for_printer_validates_positive_int():
    assert camera_control.stream_name_for_printer(11) == "printer_11"
    assert camera_control.stream_name_for_printer("12") == "printer_12"
    for invalid in (0, -1, True, False, "abc", None):
        with pytest.raises((TypeError, ValueError)):
            camera_control.stream_name_for_printer(invalid)


def test_camera_state_fails_closed_on_missing_corrupt_or_non_bool(tmp_path):
    missing = tmp_path / "missing.json"
    assert camera_control.is_cameras_enabled(state_path=missing) is False
    assert camera_control.load_camera_state(state_path=missing)["enabled"] is False

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not-json", encoding="utf-8")
    assert camera_control.is_cameras_enabled(state_path=bad_json) is False

    non_dict = tmp_path / "list.json"
    non_dict.write_text('["true"]', encoding="utf-8")
    assert camera_control.is_cameras_enabled(state_path=non_dict) is False

    for bad_enabled in (1, "true", "yes", None, []):
        non_bool = tmp_path / "nonbool.json"
        non_bool.write_text(json.dumps({"enabled": bad_enabled}), encoding="utf-8")
        assert camera_control.is_cameras_enabled(state_path=non_bool) is False


def test_set_cameras_enabled_persists_atomically_with_0640_mode(tmp_path):
    state_file = tmp_path / "data" / "camera_state.json"

    enabled_state = camera_control.set_cameras_enabled(
        True, reason="Approved by Anthony", updated_by="admin-cli", state_path=state_file
    )
    assert enabled_state["enabled"] is True
    assert enabled_state["reason"] == "Approved by Anthony"
    assert enabled_state["updated_by"] == "admin-cli"
    assert enabled_state["updated_at"]
    assert stat.S_IMODE(state_file.stat().st_mode) == 0o640
    assert camera_control.is_cameras_enabled(state_path=state_file) is True

    disabled_state = camera_control.set_cameras_enabled(
        False, reason="Maintenance", state_path=state_file
    )
    assert disabled_state["enabled"] is False
    assert camera_control.is_cameras_enabled(state_path=state_file) is False

    with pytest.raises(ValueError):
        camera_control.set_cameras_enabled("true", state_path=state_file)


def test_build_and_write_go2rtc_config_loopback_only_and_excludes_p1s(tmp_path):
    printers = [
        {
            "id": 1,
            "name": "P1S Unit",
            "model": "P1S",
            "ip": "192.168.6.10",
            "serial": "SER_P1S_01",
            "access_code": "P1S_SECRET",
        },
        {
            "id": 11,
            "name": "X1E Unit",
            "model": "X1E",
            "ip": "192.168.2.11",
            "serial": "SER_X1E_11",
            "access_code": "CODE@11/#:?",
        },
        {
            "id": 19,
            "name": "H2D Unit",
            "model": "H2D",
            "ip": "192.168.1.19",
            "serial": "SER_H2D_19",
            "access_code": "H2DCODE19",
        },
    ]

    yaml_text = camera_control.build_go2rtc_config(printers)
    assert 'api:\n  listen: "127.0.0.1:1984"' in yaml_text
    assert 'rtsp:\n  listen: ""' in yaml_text
    assert 'webrtc:\n  listen: "127.0.0.1:8555"' in yaml_text
    assert "0.0.0.0" not in yaml_text
    assert "printer_1:" not in yaml_text
    assert "P1S_SECRET" not in yaml_text
    assert "192.168.6.10" not in yaml_text
    assert "SER_P1S_01" not in yaml_text
    assert "SER_X1E_11" not in yaml_text
    assert (
        'printer_11: "rtspx://bblp:CODE%4011%2F%23%3A%3F@192.168.2.11:322/streaming/live/1"'
        in yaml_text
    )
    assert (
        'printer_19: "rtspx://bblp:H2DCODE19@192.168.1.19:322/streaming/live/1"'
        in yaml_text
    )

    runtime_cfg = tmp_path / "go2rtc.runtime.yaml"
    camera_control.write_runtime_go2rtc_config(printers, config_path=runtime_cfg)
    assert stat.S_IMODE(runtime_cfg.stat().st_mode) == 0o600
    assert camera_control.remove_runtime_go2rtc_config(config_path=runtime_cfg) is True
    assert not runtime_cfg.exists()
    assert camera_control.remove_runtime_go2rtc_config(config_path=runtime_cfg) is False


def test_reconcile_camera_service_starts_when_enabled_and_purges_when_disabled(tmp_path):
    state_file = tmp_path / "camera_state.json"
    runtime_cfg = tmp_path / "go2rtc.runtime.yaml"
    printers = [
        {"id": 11, "model": "X1E", "ip": "192.0.2.11", "access_code": "CODE11"},
    ]
    commands = []

    def fake_run(cmd, **_kwargs):
        commands.append(cmd)
        action = cmd[-2]
        if action == "start":
            return subprocess.CompletedProcess(cmd, returncode=0, stdout="go2rtc: started", stderr="")
        return subprocess.CompletedProcess(
            cmd, returncode=1, stdout="go2rtc: ERROR (not running)", stderr="NOT_RUNNING"
        )

    # Default disabled -> stops go2rtc and deletes stale runtime config
    runtime_cfg.write_text("stale", encoding="utf-8")
    res_off = camera_control.reconcile_camera_service(
        printers, state_path=state_file, runtime_config_path=runtime_cfg, run_cmd=fake_run
    )
    assert res_off["enabled"] is False
    assert res_off["service_action"] == "stop"
    assert res_off["service_ok"] is True
    assert not runtime_cfg.exists()

    # Enabled -> writes 0600 runtime config and starts go2rtc
    camera_control.set_cameras_enabled(True, state_path=state_file)
    res_on = camera_control.reconcile_camera_service(
        printers, state_path=state_file, runtime_config_path=runtime_cfg, run_cmd=fake_run
    )
    assert res_on["enabled"] is True
    assert res_on["service_action"] == "start"
    assert res_on["service_ok"] is True
    assert runtime_cfg.exists()
    assert stat.S_IMODE(runtime_cfg.stat().st_mode) == 0o600
    assert commands == [["supervisorctl", "-c", camera_control.SUPERVISOR_CONFIG_PATH, "stop", "go2rtc"],
                        ["supervisorctl", "-c", camera_control.SUPERVISOR_CONFIG_PATH, "start", "go2rtc"]]


def test_reconcile_camera_service_restarts_only_when_config_changed(tmp_path):
    state_file = tmp_path / "camera_state.json"
    runtime_cfg = tmp_path / "go2rtc.runtime.yaml"
    printers = [
        {"id": 11, "model": "X1E", "ip": "192.0.2.11", "access_code": "CODE11"},
    ]
    camera_control.set_cameras_enabled(True, state_path=state_file)
    camera_control.write_runtime_go2rtc_config(printers, config_path=runtime_cfg)

    commands = []

    def fake_run(cmd, **_kwargs):
        commands.append(cmd)
        action = cmd[-2]
        if action == "start":
            return subprocess.CompletedProcess(
                cmd, returncode=1, stdout="go2rtc: ERROR (already started)", stderr="ALREADY_STARTED"
            )
        if action == "restart":
            return subprocess.CompletedProcess(cmd, returncode=0, stdout="go2rtc: restarted", stderr="")
        return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    # Unchanged config -> no restart
    res_same = camera_control.reconcile_camera_service(
        printers, state_path=state_file, runtime_config_path=runtime_cfg, run_cmd=fake_run
    )
    assert res_same["service_action"] == "start"
    assert res_same["service_ok"] is True
    assert res_same["service_status"] == "already-started"
    assert [c[-2:] for c in commands] == [["start", "go2rtc"]]

    # Updated config -> triggers restart
    commands.clear()
    updated_printers = [
        {"id": 11, "model": "X1E", "ip": "192.0.2.11", "access_code": "NEWCODE11"},
        {"id": 19, "model": "H2D", "ip": "192.0.2.19", "access_code": "H2DCODE19"},
    ]
    res_changed = camera_control.reconcile_camera_service(
        updated_printers, state_path=state_file, runtime_config_path=runtime_cfg, run_cmd=fake_run
    )
    assert res_changed["service_action"] == "restart"
    assert res_changed["service_ok"] is True
    assert res_changed["service_status"] == "restarted"
    assert [c[-2:] for c in commands] == [["start", "go2rtc"], ["restart", "go2rtc"]]
    assert stat.S_IMODE(runtime_cfg.stat().st_mode) == 0o600
    assert "NEWCODE11" in runtime_cfg.read_text(encoding="utf-8")


def test_camera_control_enable_fails_fast_when_printers_config_invalid(tmp_path, monkeypatch, capsys):
    state_file = tmp_path / "camera_state.json"
    runtime_cfg = tmp_path / "go2rtc.runtime.yaml"
    missing_printers = tmp_path / "missing_printers.json"

    monkeypatch.setenv("CAMERA_STATE_PATH", str(state_file))
    monkeypatch.setenv("GO2RTC_RUNTIME_CONFIG_PATH", str(runtime_cfg))
    monkeypatch.setenv("PRINTERS_CONFIG_PATH", str(missing_printers))
    monkeypatch.setattr(
        camera_control.subprocess,
        "run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout="", stderr=""),
    )

    assert camera_control.main(["enable"]) == 1
    err = capsys.readouterr().err
    assert "cameras were not enabled" in err.lower()
    assert not state_file.exists()
    assert not runtime_cfg.exists()

    # Invalid JSON with secret-looking content must fail without echoing file text
    bad_printers = tmp_path / "bad_printers.json"
    bad_printers.write_text('{"access_code": "SECRET_LEAK_TEST"', encoding="utf-8")
    monkeypatch.setenv("PRINTERS_CONFIG_PATH", str(bad_printers))

    assert camera_control.main(["enable"]) == 1
    err_bad = capsys.readouterr().err
    assert "cameras were not enabled" in err_bad.lower()
    assert "SECRET_LEAK_TEST" not in err_bad
    assert not state_file.exists()
    assert not runtime_cfg.exists()

    # status and disable still succeed cleanly when printers.json is missing/invalid
    monkeypatch.setenv("PRINTERS_CONFIG_PATH", str(missing_printers))
    assert camera_control.main(["status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["enabled"] is False
    assert camera_control.main(["disable"]) == 0


def test_camera_control_cli_never_leaks_secrets(tmp_path, monkeypatch, capsys):
    state_file = tmp_path / "camera_state.json"
    runtime_cfg = tmp_path / "go2rtc.runtime.yaml"
    printers_file = tmp_path / "printers.json"
    printers_file.write_text(
        json.dumps([
            {
                "id": 1,
                "name": "P1S",
                "model": "P1S",
                "ip": "192.168.6.10",
                "serial": "CLI_SER_P1S",
                "access_code": "CLI_CODE_P1S",
            },
            {
                "id": 11,
                "name": "X1E",
                "model": "X1E",
                "ip": "192.168.2.11",
                "serial": "CLI_SER_X1E",
                "access_code": "CLI_CODE_X1E",
            },
        ]),
        encoding="utf-8",
    )

    monkeypatch.setenv("CAMERA_STATE_PATH", str(state_file))
    monkeypatch.setenv("GO2RTC_RUNTIME_CONFIG_PATH", str(runtime_cfg))
    monkeypatch.setenv("PRINTERS_CONFIG_PATH", str(printers_file))
    monkeypatch.setattr(
        camera_control.subprocess,
        "run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout="", stderr=""),
    )

    assert camera_control.main(["status", "--json"]) == 0
    status_out = capsys.readouterr().out
    parsed = json.loads(status_out)
    assert parsed["enabled"] is False
    assert parsed["supported_count"] == 1
    assert parsed["unsupported_models"] == ["P1S"]

    assert camera_control.main(["enable", "--reason", "Approved"]) == 0
    enable_out = capsys.readouterr().out
    assert "ENABLED" in enable_out
    assert runtime_cfg.exists()

    assert camera_control.main(["disable", "--reason", "Done"]) == 0
    disable_out = capsys.readouterr().out
    assert "DISABLED" in disable_out
    assert not runtime_cfg.exists()

    combined = status_out + enable_out + disable_out
    for secret in (
        "192.168.6.10",
        "192.168.2.11",
        "CLI_SER_P1S",
        "CLI_SER_X1E",
        "CLI_CODE_P1S",
        "CLI_CODE_X1E",
        "rtspx://",
    ):
        assert secret not in combined


def test_go2rtc_runner_exits_cleanly_without_spawning_when_disabled(tmp_path):
    state_file = tmp_path / "camera_state.json"
    runtime_cfg = tmp_path / "go2rtc.runtime.yaml"
    runtime_cfg.write_text("stale-config", encoding="utf-8")
    out = io.StringIO()

    def forbid_popen(*_args, **_kwargs):
        raise AssertionError("go2rtc binary must not spawn when cameras are disabled")

    exit_code = go2rtc_runner.run(
        state_path=state_file,
        runtime_config_path=runtime_cfg,
        popen_cls=forbid_popen,
        out_stream=out,
    )

    assert exit_code == 0
    assert not runtime_cfg.exists()
    assert "disabled" in out.getvalue().lower()


def test_go2rtc_runner_scrubs_output_and_deletes_runtime_config_on_exit(tmp_path):
    state_file = tmp_path / "camera_state.json"
    runtime_cfg = tmp_path / "go2rtc.runtime.yaml"
    printers_file = tmp_path / "printers.json"
    printers_file.write_text(
        json.dumps([
            {
                "id": 11,
                "name": "X1E",
                "model": "X1E",
                "ip": "192.168.2.11",
                "serial": "RUNNER_SER_11",
                "access_code": "RUNNER@CODE11",
            }
        ]),
        encoding="utf-8",
    )
    camera_control.set_cameras_enabled(True, state_path=state_file)
    out = io.StringIO()
    spawned = []

    class FakeProc:
        def __init__(self, cmd, **_kwargs):
            spawned.append(cmd)
            assert runtime_cfg.exists()
            assert stat.S_IMODE(runtime_cfg.stat().st_mode) == 0o600
            self.stdout = io.StringIO(
                "ERR dial rtspx://bblp:RUNNER%40CODE11@192.168.2.11:322/streaming/live/1\n"
                "ERR raw RUNNER@CODE11 encoded RUNNER%40CODE11 serial RUNNER_SER_11\n"
            )
            self._done = False

        def poll(self):
            return 0 if self._done else None

        def wait(self, timeout=None):
            self._done = True
            return 0

        def terminate(self):
            self._done = True

        def kill(self):
            self._done = True

    exit_code = go2rtc_runner.run(
        go2rtc_binary="/usr/local/bin/go2rtc",
        state_path=state_file,
        printers_config_path=printers_file,
        runtime_config_path=runtime_cfg,
        popen_cls=FakeProc,
        out_stream=out,
    )

    assert exit_code == 0
    assert spawned == [["/usr/local/bin/go2rtc", "-config", str(runtime_cfg)]]
    assert not runtime_cfg.exists()
    scrubbed = out.getvalue()
    assert "rtspx://" not in scrubbed
    assert "RUNNER@CODE11" not in scrubbed
    assert "RUNNER%40CODE11" not in scrubbed
    assert "RUNNER_SER_11" not in scrubbed
    assert "[REDACTED_STREAM]" in scrubbed
    assert "[REDACTED]" in scrubbed
