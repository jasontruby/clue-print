#!/usr/bin/env python3
"""Read-only status API for the Bambu farm dashboard."""

import csv
import io
import json
import logging
import os
import ssl
import sqlite3
import urllib.error
import urllib.request
from threading import BoundedSemaphore, RLock, Thread
from datetime import datetime, timedelta, timezone

import paho.mqtt.client as mqtt
from flask import Flask, Response, jsonify, request
from waitress import serve

from app.camera_control import (
    get_camera_state_path,
    get_go2rtc_api_base,
    is_camera_supported,
    load_camera_state,
    reconcile_camera_service,
    stream_name_for_printer,
)
from app.history_store import HistoryStore
from app.log_sanitizer import SecretRedactingFilter, install_log_redaction
from app.mqtt_pushall import request_p1s_full_status
from app.status_serializer import sanitize_printer_status

app = Flask(__name__)
logger = logging.getLogger("flask.app")

CONFIG_FILE = "/app/config/printers.json"
SERVER_HOST = "127.0.0.1"
SERVER_PORT = 5001
SERVER_THREADS = 8
printer_configs = []
printer_status = {}
mqtt_clients = {}
status_lock = RLock()
history_store = None
MAX_HISTORY_EXPORT_ROWS = 10000
CAMERA_SNAPSHOT_SEMAPHORE = BoundedSemaphore(4)
CAMERA_SNAPSHOT_ACQUIRE_TIMEOUT = 1.5
CAMERA_SNAPSHOT_UPSTREAM_TIMEOUT = 4.0
CAMERA_SNAPSHOT_MAX_BYTES = 5 * 1024 * 1024
_camera_state_cache = {"key": None, "state": None}
_camera_state_lock = RLock()

RUN_EXPORT_COLUMNS = (
    ("Started (UTC)", "started_at", "text"),
    ("Ended (UTC)", "ended_at", "text"),
    ("Printer", "printer_name", "text"),
    ("Printer ID", "printer_id", "number"),
    ("Model", "model", "text"),
    ("Job name", "job_name", "text"),
    ("Outcome", "outcome", "text"),
    ("Progress (%)", "last_progress_pct", "number"),
)
EVENT_EXPORT_COLUMNS = (
    ("Occurred (UTC)", "occurred_at", "text"),
    ("Printer", "printer_name", "text"),
    ("Printer ID", "printer_id", "number"),
    ("Model", "model", "text"),
    ("Event", "event_type", "text"),
    ("State", "state", "text"),
    ("Job name", "job_name", "text"),
    ("Progress (%)", "progress_pct", "number"),
)


def max_printers_limit():
    """Return the optional printer cap; unset, 0, or "unlimited" means no cap."""
    raw = os.environ.get("MAX_PRINTERS", "").strip().lower()
    if raw in ("", "0", "unlimited", "infinite", "none"):
        return None
    limit = int(raw)
    if limit < 0:
        raise ValueError("MAX_PRINTERS must be zero, unlimited, or a positive number")
    return limit


def load_config():
    """Load and validate the required host-mounted printer configuration."""
    with open(CONFIG_FILE, encoding="utf-8") as config_file:
        data = json.load(config_file)

    printers = data.get("printers") if isinstance(data, dict) else data
    if not isinstance(printers, list):
        raise ValueError("Printer configuration is invalid")
    max_printers = max_printers_limit()
    if max_printers is not None and len(printers) > max_printers:
        raise ValueError("Printer configuration exceeds MAX_PRINTERS")

    normalized = []
    seen_ids = set()
    required_fields = ("name", "model", "ip", "access_code")
    for index, printer in enumerate(printers, start=1):
        if not isinstance(printer, dict) or any(
            not isinstance(printer.get(field), str) or not printer[field].strip()
            for field in required_fields
        ):
            raise ValueError("Printer configuration contains an invalid entry")
        serial = printer.get("serial", "")
        if serial is not None and not isinstance(serial, str):
            raise ValueError("Printer configuration contains an invalid serial")

        printer_id = printer.get("id", index)
        if isinstance(printer_id, bool):
            raise ValueError("Printer configuration contains an invalid id")
        try:
            printer_id = int(printer_id)
        except (TypeError, ValueError) as error:
            raise ValueError("Printer configuration contains an invalid id") from error
        if printer_id in seen_ids:
            raise ValueError("Printer configuration contains duplicate ids")
        seen_ids.add(printer_id)

        normalized.append({**printer, "id": printer_id})

    return normalized


def parse_bambu_status(payload):
    """Convert a Bambu MQTT report into the telemetry used by the dashboard.

    X1/H2-series printers send partial (delta) reports between full ones, so a
    field missing from the report is returned as None rather than a default.
    """
    try:
        data = json.loads(payload)
        print_data = data.get("print", {})
        if not isinstance(print_data, dict):
            return None

        state = print_data.get("gcode_state")
        state = str(state) if state is not None else None
        status = {
            "connected": True,
            "printing": bool(state) and state.upper() in ("RUNNING", "PAUSE"),
            "bed_temp": print_data.get("bed_temper"),
            "bed_target": print_data.get("bed_target_temper"),
            "nozzle_temp": print_data.get("nozzle_temper"),
            "nozzle_target": print_data.get("nozzle_target_temper"),
            "print_progress": print_data.get("mc_percent"),
            "print_time_remaining": print_data.get("mc_remaining_time"),
            "print_file": print_data.get("gcode_file"),
            "print_status": state,
            "ams": [],
        }

        ams_data = print_data.get("ams", {})
        if isinstance(ams_data, dict):
            for unit in ams_data.get("ams", []):
                if not isinstance(unit, dict):
                    continue
                for tray in unit.get("tray", []):
                    if not isinstance(tray, dict):
                        continue
                    color = tray.get("tray_color", "CCCCCC")
                    if isinstance(color, str):
                        color = color[:6].upper()
                    else:
                        color = "CCCCCC"
                    material = tray.get("tray_type", "")
                    status["ams"].append({
                        "id": str(tray.get("id", "")),
                        "color": color,
                        "type": material,
                        "name": tray.get("tray_sub_brands", ""),
                        "empty": not bool(material),
                    })
        return status
    except (TypeError, ValueError, AttributeError):
        logger.warning("Discarded an invalid printer status message")
        return None


def on_connect(client, userdata, flags, result_code):
    printer_id = userdata["printer_id"]
    if result_code != 0:
        logger.warning("MQTT connection failed for printer %s", printer_id)
        with status_lock:
            printer_status[printer_id]["connected"] = False
        record_history(printer_id)
        return

    client.subscribe(f"device/{userdata['serial']}/report")
    with status_lock:
        printer_status[printer_id]["connected"] = True

    try:
        request_p1s_full_status(client, userdata["serial"], userdata["model"])
    except (OSError, ValueError, RuntimeError) as error:
        logger.warning(
            "Initial status request failed for printer %s (%s)",
            printer_id,
            type(error).__name__,
        )


def on_message(client, userdata, message):
    printer_id = userdata["printer_id"]
    status = parse_bambu_status(message.payload)
    if status is None:
        return

    with status_lock:
        current = printer_status[printer_id]
        current["connected"] = True
        current["last_updated"] = datetime.now(timezone.utc)
        # Merge only the fields present in this report; partial reports must not zero the rest.
        for key in (
            "bed_temp", "bed_target", "nozzle_temp", "nozzle_target",
            "print_progress", "print_time_remaining",
        ):
            if status[key] is not None:
                current[key] = status[key]

        new_state = (status["print_status"] or "").upper()
        if status["print_file"] or new_state in (
            "RUNNING", "PAUSE", "IDLE", "FINISH", "FAILED"
        ):
            if status["print_file"] is not None:
                current["print_file"] = status["print_file"]
            if status["print_status"] is not None:
                current["print_status"] = status["print_status"]
        if status["ams"]:
            current["ams"] = status["ams"]
    record_history(printer_id)


def on_disconnect(client, userdata, result_code):
    printer_id = userdata["printer_id"]
    with status_lock:
        if printer_id in printer_status:
            printer_status[printer_id]["connected"] = False
    record_history(printer_id)


def connect_printer_mqtt(printer):
    printer_id = printer["id"]
    with status_lock:
        printer_status[printer_id] = {
            "connected": False,
            "print_status": "offline",
            "print_file": "",
            "print_progress": 0,
            "print_time_remaining": 0,
            "bed_temp": 0,
            "bed_target": 0,
            "nozzle_temp": 0,
            "nozzle_target": 0,
            "ams": [],
            "last_updated": None,
        }

    serial = printer.get("serial") or ""
    if not isinstance(serial, str):
        serial = ""
    serial = serial.strip()
    if not serial:
        logger.warning("Skipping MQTT connection for printer %s without a serial", printer_id)
        return

    try:
        client = mqtt.Client(userdata={
            "printer_id": printer_id,
            "serial": serial,
            "model": printer["model"],
        })
        client.username_pw_set(username="bblp", password=printer["access_code"])
        client.tls_set(cert_reqs=ssl.CERT_NONE)
        client.tls_insecure_set(True)
        client.on_connect = on_connect
        client.on_message = on_message
        client.on_disconnect = on_disconnect
        client.reconnect_delay_set(min_delay=1, max_delay=60)
        client.connect_async(printer["ip"], 8883, 60)
        client.loop_start()
        mqtt_clients[printer_id] = client
    except (OSError, ValueError, RuntimeError) as error:
        logger.warning(
            "Unable to connect to printer %s (%s)",
            printer_id,
            type(error).__name__,
        )


def _install_waitress_log_redaction(printers):
    """Ensure Waitress server loggers also enforce SEC-02 secret redaction."""
    secrets = []
    for printer in printers:
        secrets.extend([printer.get("access_code", ""), printer.get("serial", "")])
    redactor = SecretRedactingFilter(secrets)
    for logger_name in ("waitress", "waitress.queue"):
        target_logger = logging.getLogger(logger_name)
        target_logger.filters = [
            existing
            for existing in target_logger.filters
            if not isinstance(existing, SecretRedactingFilter)
        ]
        target_logger.addFilter(redactor)
        for handler in target_logger.handlers:
            handler.filters = [
                existing
                for existing in handler.filters
                if not isinstance(existing, SecretRedactingFilter)
            ]
            handler.addFilter(redactor)


def initialize_status_api():
    global history_store, printer_configs
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    printer_configs = load_config()
    install_log_redaction(printer_configs)
    _install_waitress_log_redaction(printer_configs)
    history_store = HistoryStore(
        db_path=os.environ.get("HISTORY_DB_PATH", "/app/data/history.sqlite3"),
        active_sample_seconds=os.environ.get("HISTORY_ACTIVE_SAMPLE_SECONDS", "60"),
        idle_sample_seconds=os.environ.get("HISTORY_IDLE_SAMPLE_SECONDS", "300"),
        sample_retention_days=os.environ.get("HISTORY_SAMPLE_RETENTION_DAYS", "90"),
        event_retention_days=os.environ.get("HISTORY_EVENT_RETENTION_DAYS", "365"),
    )
    if not history_store.start():
        logger.error("Historical storage is unavailable; live status will continue")
    try:
        reconcile_camera_service(printer_configs)
    except Exception as error:
        logger.warning(
            "Camera service reconciliation skipped (%s)",
            type(error).__name__,
        )


def _current_camera_state():
    """Read persisted camera state with stat-keyed caching for instant CLI updates."""
    path = get_camera_state_path()
    try:
        stat_result = path.stat()
    except OSError:
        with _camera_state_lock:
            _camera_state_cache["key"] = None
            _camera_state_cache["state"] = None
        return {"enabled": False, "updated_at": None, "updated_by": None, "reason": ""}

    cache_key = (str(path), stat_result.st_ino, stat_result.st_mtime_ns, stat_result.st_size)
    with _camera_state_lock:
        if _camera_state_cache["key"] == cache_key and _camera_state_cache["state"] is not None:
            return dict(_camera_state_cache["state"])

    state = load_camera_state(state_path=path)
    with _camera_state_lock:
        _camera_state_cache["key"] = cache_key
        _camera_state_cache["state"] = dict(state)
    return state


def _fetch_camera_snapshot(printer_id):
    """Fetch a single JPEG frame from loopback go2rtc with strict size/type guards."""
    stream_name = stream_name_for_printer(printer_id)
    url = f"{get_go2rtc_api_base()}/api/frame.jpeg?src={stream_name}"
    with urllib.request.urlopen(url, timeout=CAMERA_SNAPSHOT_UPSTREAM_TIMEOUT) as response:
        if getattr(response, "status", 200) != 200:
            raise ValueError("unexpected upstream status")
        content_type = (response.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type != "image/jpeg":
            raise ValueError("unexpected upstream content type")
        data = response.read(CAMERA_SNAPSHOT_MAX_BYTES + 1)
    if not data or len(data) > CAMERA_SNAPSHOT_MAX_BYTES:
        raise ValueError("invalid snapshot payload size")
    return data


def connect_configured_printers():
    for printer in printer_configs:
        connect_printer_mqtt(printer)


def _dashboard_status(printer, cameras_enabled=None):
    printer_id = printer["id"]
    with status_lock:
        telemetry = dict(printer_status.get(printer_id, {}))

    online = telemetry.get("connected", False)
    raw_state = str(telemetry.get("print_status", "offline")).upper()
    state = {
        "RUNNING": "printing",
        "PAUSE": "paused",
        "FINISH": "finished",
        "FAILED": "error",
        "IDLE": "idle",
    }.get(raw_state, "offline" if not online else "idle")
    remaining = telemetry.get("print_time_remaining", 0)
    try:
        remaining = max(0, int(remaining))
    except (TypeError, ValueError):
        remaining = 0

    last_updated = telemetry.get("last_updated")
    eta = None
    if last_updated and remaining:
        eta = (last_updated + timedelta(minutes=remaining)).isoformat()

    if cameras_enabled is None:
        cameras_enabled = bool(_current_camera_state()["enabled"])
    camera_supported = is_camera_supported(printer.get("model"))
    camera_enabled = bool(camera_supported and cameras_enabled)

    raw = {
        "id": printer_id,
        "name": printer["name"],
        "model": printer["model"],
        "online": online,
        "state": state,
        "job_name": telemetry.get("print_file", ""),
        "progress_pct": telemetry.get("print_progress", 0),
        "remaining_mins": remaining,
        "eta": eta,
        "nozzle_temp": telemetry.get("nozzle_temp", 0),
        "nozzle_target": telemetry.get("nozzle_target", 0),
        "bed_temp": telemetry.get("bed_temp", 0),
        "bed_target": telemetry.get("bed_target", 0),
        "ams_slots": telemetry.get("ams", []),
        "alerts": [],
        "last_updated": last_updated.isoformat() if last_updated else None,
        "camera_supported": camera_supported,
        "camera_enabled": camera_enabled,
    }
    return sanitize_printer_status(
        raw, secrets=(printer.get("access_code", ""), printer.get("serial", ""))
    )


def record_history(printer_id):
    if history_store is None:
        return
    printer = next(
        (configured for configured in printer_configs if configured["id"] == printer_id),
        None,
    )
    if printer is None:
        return
    history_store.submit(_dashboard_status(printer))


def _history_integer(name, default, minimum, maximum):
    value = request.args.get(name)
    if value is None:
        return default
    try:
        parsed = int(value)
    except ValueError:
        raise ValueError(f"{name} must be an integer") from None
    if not minimum <= parsed <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return parsed


def _history_time_bound(value, inclusive_end=False):
    if not value:
        return None
    try:
        if len(value) == 10:
            parsed = datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
            if inclusive_end:
                parsed += timedelta(days=1)
        else:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            parsed = parsed.astimezone(timezone.utc)
    except ValueError:
        raise ValueError("from and to must be ISO dates or timestamps") from None
    return parsed.isoformat(timespec="microseconds")


def _history_error_response():
    if history_store is None or not history_store.healthy:
        return jsonify({"error": "History storage is unavailable"}), 503
    return None


def _spreadsheet_safe_text(value):
    text = "" if value is None else str(value)
    text = "".join(
        " " if ord(character) < 32 or ord(character) == 127 else character
        for character in text
    )
    if text.lstrip("\ufeff").lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _history_csv_response(kind, rows, columns):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow([header for header, _, _ in columns])
    for row in rows:
        writer.writerow([
            _spreadsheet_safe_text(row.get(key))
            if value_type == "text"
            else ("" if row.get(key) is None else row[key])
            for _, key, value_type in columns
        ])

    return Response(
        "\ufeff" + output.getvalue(),
        content_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="printer-history-{kind}.csv"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.get("/api/status/printers")
def get_all_status():
    cameras_enabled = bool(_current_camera_state()["enabled"])
    return jsonify([
        _dashboard_status(printer, cameras_enabled=cameras_enabled)
        for printer in printer_configs
    ])


@app.get("/api/status/printers/<int:printer_id>")
def get_printer_status(printer_id):
    for printer in printer_configs:
        if printer["id"] == printer_id:
            return jsonify(_dashboard_status(printer))
    return jsonify({"error": "Printer not found"}), 404


@app.get("/api/status/camera/state")
def get_camera_state():
    state = _current_camera_state()
    supported_count = sum(
        1 for printer in printer_configs if is_camera_supported(printer.get("model"))
    )
    unsupported_models = sorted({
        str(printer.get("model")).strip()
        for printer in printer_configs
        if printer.get("model") and not is_camera_supported(printer.get("model"))
    })
    return jsonify({
        "enabled": bool(state["enabled"]),
        "updated_at": state.get("updated_at"),
        "supported_count": supported_count,
        "unsupported_models": unsupported_models,
    })


@app.get("/api/status/printers/<int:printer_id>/camera/snapshot")
def get_printer_camera_snapshot(printer_id):
    if not _current_camera_state()["enabled"]:
        return jsonify({"error": "Cameras are disabled by administrator"}), 403

    printer = next(
        (configured for configured in printer_configs if configured["id"] == printer_id),
        None,
    )
    if printer is None:
        return jsonify({"error": "Printer not found"}), 404
    if not is_camera_supported(printer.get("model")):
        return jsonify({"error": "Camera not supported for this printer model"}), 404

    acquired = CAMERA_SNAPSHOT_SEMAPHORE.acquire(timeout=CAMERA_SNAPSHOT_ACQUIRE_TIMEOUT)
    if not acquired:
        return jsonify({"error": "Camera feed is currently unavailable"}), 503

    try:
        frame = _fetch_camera_snapshot(printer_id)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        logger.warning(
            "Camera snapshot unavailable for printer %s (%s)",
            printer_id,
            type(error).__name__,
        )
        return jsonify({"error": "Camera feed is currently unavailable"}), 503
    finally:
        CAMERA_SNAPSHOT_SEMAPHORE.release()

    return Response(
        frame,
        status=200,
        mimetype="image/jpeg",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.get("/api/status/history/health")
def get_history_health():
    if history_store is None:
        return jsonify({"available": False}), 503
    health = history_store.health()
    return jsonify(health), 200 if health["available"] else 503


@app.get("/api/status/history/runs")
def get_history_runs():
    unavailable = _history_error_response()
    if unavailable:
        return unavailable
    try:
        printer_id = request.args.get("printer_id")
        if printer_id is not None:
            printer_id = int(printer_id)
            if printer_id < 1:
                raise ValueError("printer_id must be positive")
        outcome = request.args.get("outcome")
        if outcome and outcome not in {
            "in_progress", "completed", "failed", "stopped", "interrupted", "replaced"
        }:
            raise ValueError("outcome is invalid")
        query = request.args.get("q", "").strip()
        if len(query) > 120:
            raise ValueError("q must be 120 characters or fewer")
        start_at = _history_time_bound(request.args.get("from"))
        end_at = _history_time_bound(request.args.get("to"), inclusive_end=True)
        page = _history_integer("page", 1, 1, 100000)
        page_size = _history_integer("page_size", 50, 1, 100)
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    try:
        result = history_store.list_runs(
            printer_id=printer_id,
            outcome=outcome,
            query=query,
            start_at=start_at,
            end_at=end_at,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
    except (OSError, sqlite3.Error):
        logger.error("History query failed")
        return jsonify({"error": "History query failed"}), 503
    result.update({"page": page, "page_size": page_size})
    return jsonify(result)


@app.get("/api/status/history/runs/<int:run_id>/samples")
def get_history_samples(run_id):
    unavailable = _history_error_response()
    if unavailable:
        return unavailable
    try:
        samples = history_store.list_samples(run_id, limit=500)
    except (OSError, sqlite3.Error, ValueError):
        logger.error("History sample query failed")
        return jsonify({"error": "History query failed"}), 503
    return jsonify({"items": samples, "limit": 500})


@app.get("/api/status/history/events")
def get_history_events():
    unavailable = _history_error_response()
    if unavailable:
        return unavailable
    try:
        printer_id = request.args.get("printer_id")
        if printer_id is not None:
            printer_id = int(printer_id)
            if printer_id < 1:
                raise ValueError("printer_id must be positive")
        event_type = request.args.get("type")
        if event_type and event_type not in {
            "online", "offline", "print_started", "paused", "resumed",
            "print_completed", "print_failed", "print_stopped",
            "print_interrupted", "state_changed",
        }:
            raise ValueError("type is invalid")
        state = request.args.get("state")
        if state and state not in {
            "printing", "paused", "finished", "error", "idle", "offline"
        }:
            raise ValueError("state is invalid")
        query = request.args.get("q", "").strip()
        if len(query) > 120:
            raise ValueError("q must be 120 characters or fewer")
        start_at = _history_time_bound(request.args.get("from"))
        end_at = _history_time_bound(request.args.get("to"), inclusive_end=True)
        page = _history_integer("page", 1, 1, 100000)
        page_size = _history_integer("page_size", 50, 1, 100)
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    try:
        result = history_store.list_events(
            printer_id=printer_id,
            event_type=event_type,
            state=state,
            query=query,
            start_at=start_at,
            end_at=end_at,
            limit=page_size,
            offset=(page - 1) * page_size,
        )
    except (OSError, sqlite3.Error):
        logger.error("History event query failed")
        return jsonify({"error": "History query failed"}), 503
    result.update({"page": page, "page_size": page_size})
    return jsonify(result)


@app.get("/api/status/history/export.csv")
def export_history_csv():
    unavailable = _history_error_response()
    if unavailable:
        return unavailable
    kind = request.args.get("kind", "runs")
    if kind not in {"runs", "events"}:
        return jsonify({"error": "kind must be runs or events"}), 400
    try:
        printer_id = request.args.get("printer_id")
        if printer_id is not None:
            printer_id = int(printer_id)
            if printer_id < 1:
                raise ValueError("printer_id must be positive")
        query = request.args.get("q", "").strip()
        if len(query) > 120:
            raise ValueError("q must be 120 characters or fewer")
        start_at = _history_time_bound(request.args.get("from"))
        end_at = _history_time_bound(request.args.get("to"), inclusive_end=True)

        if kind == "runs":
            if request.args.get("state") or request.args.get("type"):
                raise ValueError("state and type filters apply only to events")
            outcome = request.args.get("outcome")
            if outcome and outcome not in {
                "in_progress", "completed", "failed", "stopped", "interrupted", "replaced"
            }:
                raise ValueError("outcome is invalid")
            result = history_store.list_runs(
                printer_id=printer_id,
                outcome=outcome,
                query=query,
                start_at=start_at,
                end_at=end_at,
                limit=MAX_HISTORY_EXPORT_ROWS + 1,
                offset=0,
            )
            columns = RUN_EXPORT_COLUMNS
        else:
            if request.args.get("outcome"):
                raise ValueError("outcome filter applies only to runs")
            event_type = request.args.get("type")
            if event_type and event_type not in {
                "online", "offline", "print_started", "paused", "resumed",
                "print_completed", "print_failed", "print_stopped",
                "print_interrupted", "state_changed",
            }:
                raise ValueError("type is invalid")
            state = request.args.get("state")
            if state and state not in {
                "printing", "paused", "finished", "error", "idle", "offline"
            }:
                raise ValueError("state is invalid")
            result = history_store.list_events(
                printer_id=printer_id,
                event_type=event_type,
                state=state,
                query=query,
                start_at=start_at,
                end_at=end_at,
                limit=MAX_HISTORY_EXPORT_ROWS + 1,
                offset=0,
            )
            columns = EVENT_EXPORT_COLUMNS
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    except (OSError, sqlite3.Error):
        logger.error("History export query failed")
        return jsonify({"error": "History export failed"}), 503

    if result["total"] > MAX_HISTORY_EXPORT_ROWS:
        return jsonify({
            "error": (
                f"Export matches more than {MAX_HISTORY_EXPORT_ROWS} rows; "
                "add filters and try again"
            )
        }), 413
    return _history_csv_response(kind, result["items"], columns)


def main():
    initialize_status_api()
    Thread(
        target=connect_configured_printers,
        name="mqtt-connect",
        daemon=True,
    ).start()
    serve(
        app,
        host=SERVER_HOST,
        port=SERVER_PORT,
        threads=SERVER_THREADS,
        ident=None,
        expose_tracebacks=False,
    )


if __name__ == "__main__":
    main()
