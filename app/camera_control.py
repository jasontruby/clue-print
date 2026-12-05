"""Host-CLI controlled, fail-closed camera state and gated go2rtc management.

Security invariants:
- SEC-01: Zero MQTT `.publish()` calls.
- SEC-02: Never prints or logs printer IPs, serials, access codes, or RTSP URLs.
- SEC-03: State mutations happen strictly via host CLI, never web endpoints.
- SEC-04: Generated go2rtc config binds exclusively to 127.0.0.1.
- NET-03: P1S printers do not serve RTSP on TCP 322 and are always excluded.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

CAMERA_STATE_PATH = "/app/data/camera_state.json"
GO2RTC_RUNTIME_CONFIG_PATH = "/tmp/go2rtc.runtime.yaml"
GO2RTC_API_BASE = "http://127.0.0.1:1984"
SUPERVISOR_CONFIG_PATH = "/etc/supervisor/supervisord.conf"
PRINTERS_CONFIG_PATH = "/app/config/printers.json"

RTSP_CAMERA_MODELS = frozenset({"X1C", "X1E", "H2D", "H2C", "X2D"})


def get_camera_state_path() -> Path:
    return Path(os.environ.get("CAMERA_STATE_PATH", CAMERA_STATE_PATH))


def get_go2rtc_runtime_config_path() -> Path:
    return Path(
        os.environ.get("GO2RTC_RUNTIME_CONFIG_PATH", GO2RTC_RUNTIME_CONFIG_PATH)
    )


def get_go2rtc_api_base() -> str:
    return os.environ.get("GO2RTC_API_BASE", GO2RTC_API_BASE).rstrip("/")


def get_printers_config_path() -> Path:
    return Path(os.environ.get("PRINTERS_CONFIG_PATH", PRINTERS_CONFIG_PATH))


def is_camera_supported(model) -> bool:
    """Return True only for Bambu models that serve LAN RTSP on TCP 322 (NET-03)."""
    if not isinstance(model, str):
        return False
    normalized = model.strip().upper()
    if not normalized or normalized == "P1S":
        return False
    return normalized in RTSP_CAMERA_MODELS


def stream_name_for_printer(printer_id) -> str:
    """Return the deterministic internal go2rtc stream name for a printer ID."""
    if isinstance(printer_id, bool):
        raise ValueError("printer_id must be a positive integer")
    parsed = int(printer_id)
    if parsed < 1:
        raise ValueError("printer_id must be a positive integer")
    return f"printer_{parsed}"


def _default_camera_state() -> dict:
    return {
        "enabled": False,
        "updated_at": None,
        "updated_by": None,
        "reason": "",
    }


def load_camera_state(state_path=None) -> dict:
    """Load persisted camera permission state, failing closed to enabled=False."""
    path = Path(state_path) if state_path is not None else get_camera_state_path()
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return _default_camera_state()

    if not isinstance(data, dict):
        return _default_camera_state()

    enabled = data.get("enabled")
    if not isinstance(enabled, bool):
        return _default_camera_state()

    updated_at = data.get("updated_at")
    updated_by = data.get("updated_by")
    reason = data.get("reason", "")
    return {
        "enabled": enabled,
        "updated_at": updated_at if isinstance(updated_at, str) else None,
        "updated_by": updated_by if isinstance(updated_by, str) else None,
        "reason": reason if isinstance(reason, str) else "",
    }


def is_cameras_enabled(state_path=None) -> bool:
    """Return True only when camera permission is explicitly persisted as True."""
    return bool(load_camera_state(state_path=state_path)["enabled"])


def _atomic_write_text(target: Path, content: str, mode: int) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return target


def set_cameras_enabled(
    enabled: bool,
    reason: str = "",
    updated_by: str = "admin-cli",
    state_path=None,
) -> dict:
    """Atomically persist the camera permission toggle with 0640 permissions."""
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")

    target = Path(state_path) if state_path is not None else get_camera_state_path()
    state = {
        "enabled": enabled,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "updated_by": str(updated_by or "admin-cli").strip() or "admin-cli",
        "reason": str(reason or "").strip(),
    }
    _atomic_write_text(target, json.dumps(state, indent=2) + "\n", mode=0o640)
    return state


def load_printers_config(config_path=None) -> list[dict]:
    """Load configured printers from printers.json with normalized integer IDs."""
    path = (
        Path(config_path) if config_path is not None else get_printers_config_path()
    )
    data = json.loads(path.read_text(encoding="utf-8"))
    printers = data.get("printers") if isinstance(data, dict) else data
    if not isinstance(printers, list):
        raise ValueError("Printer configuration is invalid")

    normalized = []
    for index, printer in enumerate(printers, start=1):
        if not isinstance(printer, dict):
            continue
        raw_id = printer.get("id", index)
        if isinstance(raw_id, bool):
            continue
        try:
            printer_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if printer_id < 1:
            continue
        normalized.append({**printer, "id": printer_id})
    return normalized


def build_go2rtc_config(printers) -> str:
    """Render loopback-only go2rtc YAML containing only RTSP-capable printers."""
    stream_lines = []
    seen_streams = set()
    for printer in printers or ():
        if not isinstance(printer, dict):
            continue
        if not is_camera_supported(printer.get("model")):
            continue
        ip = printer.get("ip")
        access_code = printer.get("access_code")
        if not isinstance(ip, str) or not ip.strip():
            continue
        if not isinstance(access_code, str) or not access_code.strip():
            continue
        try:
            stream_name = stream_name_for_printer(printer.get("id"))
        except (TypeError, ValueError):
            continue
        if stream_name in seen_streams:
            continue
        seen_streams.add(stream_name)

        encoded_code = urllib.parse.quote(access_code.strip(), safe="")
        rtsp_url = f"rtspx://bblp:{encoded_code}@{ip.strip()}:322/streaming/live/1"
        stream_lines.append(f"  {stream_name}: {json.dumps(rtsp_url)}")

    lines = [
        "# Generated at runtime by app.camera_control — do not commit.",
        "api:",
        '  listen: "127.0.0.1:1984"',
        "",
        "rtsp:",
        '  listen: ""',
        "",
        "webrtc:",
        '  listen: "127.0.0.1:8555"',
        "",
        "log:",
        "  level: error",
        "  format: text",
        "",
    ]
    if stream_lines:
        lines.append("streams:")
        lines.extend(stream_lines)
    else:
        lines.append("streams: {}")
    return "\n".join(lines) + "\n"


def write_runtime_go2rtc_config(printers, config_path=None) -> Path:
    """Atomically write the credential-bearing runtime go2rtc YAML as 0600."""
    target = (
        Path(config_path)
        if config_path is not None
        else get_go2rtc_runtime_config_path()
    )
    return _atomic_write_text(target, build_go2rtc_config(printers), mode=0o600)


def remove_runtime_go2rtc_config(config_path=None) -> bool:
    """Delete the runtime go2rtc YAML if present."""
    target = (
        Path(config_path)
        if config_path is not None
        else get_go2rtc_runtime_config_path()
    )
    try:
        target.unlink()
        return True
    except FileNotFoundError:
        return False


def _run_supervisorctl(action: str, supervisor_config: str, run_cmd) -> tuple[bool, str]:
    cmd = ["supervisorctl", "-c", str(supervisor_config), action, "go2rtc"]
    try:
        result = run_cmd(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except FileNotFoundError:
        return False, "supervisorctl-not-found"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"supervisorctl-error:{type(exc).__name__}"

    combined = ((result.stdout or "") + " " + (result.stderr or "")).upper()
    if result.returncode == 0:
        return True, "ok"
    if action == "start" and "ALREADY_STARTED" in combined:
        return True, "already-started"
    if action == "stop" and "NOT_RUNNING" in combined:
        return True, "not-running"
    return False, f"exit-{result.returncode}"


def reconcile_camera_service(
    printers,
    state_path=None,
    runtime_config_path=None,
    supervisor_config: str = SUPERVISOR_CONFIG_PATH,
    run_cmd=None,
) -> dict:
    """Align runtime go2rtc config and supervisor process state with camera_state.json."""
    runner = run_cmd or subprocess.run
    enabled = is_cameras_enabled(state_path=state_path)
    supported_count = sum(
        1
        for printer in (printers or ())
        if isinstance(printer, dict) and is_camera_supported(printer.get("model"))
    )

    if enabled:
        cfg_target = (
            Path(runtime_config_path)
            if runtime_config_path is not None
            else get_go2rtc_runtime_config_path()
        )
        try:
            previous_config = cfg_target.read_text(encoding="utf-8")
        except OSError:
            previous_config = None
        new_config = build_go2rtc_config(printers)
        _atomic_write_text(cfg_target, new_config, mode=0o600)

        service_action = "start"
        service_ok, service_status = _run_supervisorctl(
            "start", supervisor_config, runner
        )
        if service_status == "already-started" and previous_config != new_config:
            service_action = "restart"
            restart_ok, restart_status = _run_supervisorctl(
                "restart", supervisor_config, runner
            )
            service_ok = restart_ok
            service_status = "restarted" if restart_ok else restart_status

        return {
            "enabled": True,
            "supported_count": supported_count,
            "service_action": service_action,
            "service_ok": service_ok,
            "service_status": service_status,
        }

    service_ok, service_status = _run_supervisorctl("stop", supervisor_config, runner)
    remove_runtime_go2rtc_config(config_path=runtime_config_path)
    return {
        "enabled": False,
        "supported_count": supported_count,
        "service_action": "stop",
        "service_ok": service_ok,
        "service_status": service_status,
    }


def _summarize_models(printers) -> tuple[int, list[str]]:
    supported_count = sum(
        1
        for printer in (printers or ())
        if isinstance(printer, dict) and is_camera_supported(printer.get("model"))
    )
    unsupported_models = sorted({
        str(printer.get("model")).strip()
        for printer in (printers or ())
        if isinstance(printer, dict)
        and printer.get("model")
        and not is_camera_supported(printer.get("model"))
    })
    return supported_count, unsupported_models


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m app.camera_control",
        description="Host-side admin control for read-only printer camera feeds.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    status_parser = subparsers.add_parser("status", help="Show persisted camera state.")
    status_parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit status as machine-readable JSON.",
    )

    enable_parser = subparsers.add_parser(
        "enable", help="Enable camera feeds and start gated go2rtc."
    )
    enable_parser.add_argument(
        "--reason",
        default="",
        help="Optional operator note recorded in camera_state.json.",
    )

    disable_parser = subparsers.add_parser(
        "disable", help="Disable camera feeds, stop go2rtc, and purge runtime config."
    )
    disable_parser.add_argument(
        "--reason",
        default="",
        help="Optional operator note recorded in camera_state.json.",
    )

    args = parser.parse_args(argv)

    if args.command == "status":
        try:
            printers = load_printers_config()
        except (OSError, ValueError):
            printers = []
        supported_count, unsupported_models = _summarize_models(printers)
        state = load_camera_state()
        payload = {
            "enabled": state["enabled"],
            "updated_at": state["updated_at"],
            "updated_by": state["updated_by"],
            "reason": state["reason"],
            "supported_count": supported_count,
            "unsupported_models": unsupported_models,
        }
        if args.as_json:
            print(json.dumps(payload, indent=2))
        else:
            status_label = "ENABLED" if payload["enabled"] else "DISABLED (default)"
            print(f"Cameras: {status_label}")
            print(f"RTSP-capable printers: {supported_count}")
            if unsupported_models:
                print(
                    f"Status-only models (NET-03): {', '.join(unsupported_models)}"
                )
            if payload["updated_at"]:
                print(
                    f"Last updated: {payload['updated_at']} by "
                    f"{payload['updated_by'] or 'unknown'}"
                )
            if payload["reason"]:
                print(f"Reason: {payload['reason']}")
        return 0

    if args.command == "enable":
        try:
            printers = load_printers_config()
        except (OSError, ValueError) as exc:
            print(
                f"Error: unable to load printer configuration ({type(exc).__name__}); "
                "cameras were not enabled.",
                file=sys.stderr,
            )
            return 1
        state = set_cameras_enabled(True, reason=args.reason, updated_by="admin-cli")
        result = reconcile_camera_service(printers)
        print(
            f"Cameras ENABLED ({state['updated_at']}). "
            f"Configured {result['supported_count']} RTSP-capable printer(s); "
            f"go2rtc {result['service_action']}: {result['service_status']}."
        )
        print(
            "Reminder (NET-03): Ensure TCP 322 firewall rules are approved before "
            "expecting live frames; P1S units remain status-only."
        )
        return 0

    if args.command == "disable":
        state = set_cameras_enabled(False, reason=args.reason, updated_by="admin-cli")
        result = reconcile_camera_service([])
        print(
            f"Cameras DISABLED ({state['updated_at']}). "
            f"go2rtc stop: {result['service_status']}; runtime config removed."
        )
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
