#!/usr/bin/env python3
"""Read-only status API hub for the Clue-Print Bambu farm dashboard."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import signal
import sqlite3
import ssl
import sys
from threading import RLock, Thread
import time

import paho.mqtt.client as mqtt
from flask import Flask, Response, jsonify, request, send_from_directory
from waitress import serve

from app.admin_http import register_admin_routes
from app.completion_photos import CompletionPhotoStore
from app.connection_diagnostics import connection_diagnostic
from app.farm_routes import register_farm_routes
from app.history_routes import register_history_routes
from app.history_store import HistoryStore
from app.log_sanitizer import SecretRedactingFilter, install_log_redaction
from app.maintenance_store import MaintenanceStore
from app.mqtt_pushall import request_p1s_full_status
from app.printer_config import read_printer_config, valid_serial
from app.snapshot_worker import SnapshotWorker
from app.stage2_sync import Stage2Store, start_stage2_sync
from app.status_serializer import sanitize_printer_status

app = Flask(__name__)
logger = logging.getLogger("flask.app")

CONFIG_FILE = os.environ.get("PRINTERS_CONFIG_PATH", "/app/config/printers.json")
WEB_ROOT = Path(__file__).resolve().parents[1] / "www"
SERVER_HOST = "127.0.0.1"
SERVER_PORT = 5001
SERVER_THREADS = 8
STATUS_CACHE_TTL_SECONDS = 1.5
printer_configs = []
printer_status = {}
mqtt_clients = {}
status_lock = RLock()
_history_gate = {}
_status_cache_version = 0
_status_response_cache = {"key": None, "body": b"", "etag": "", "built_at": 0.0}
history_store = None
maintenance_store = None
stage2_store = None
stage2_sync_stop = None
snapshot_worker = None
MAX_HISTORY_EXPORT_ROWS = 10000

_self_module = sys.modules[__name__]
register_admin_routes(app, _self_module)
register_history_routes(app, _self_module)
register_farm_routes(app, _self_module)


def _serve_local_web_enabled():
    """Enable built-in static UI + nginx-equivalent blocks for zero-Docker local runs."""
    return os.environ.get("CLUE_PRINT_SERVE_WEB", "").strip().lower() in (
        "1", "true", "yes",
    )


@app.before_request
def _local_web_guard_and_static():
    if not _serve_local_web_enabled():
        return None
    path = request.path
    if path in ("/settings.html", "/setup.html"):
        return ("Not Found", 404)
    if (
        path == "/api/"
        or path == "/api/frame.jpeg"
        or path == "/api/status/reconnect"
        or path.startswith("/api/config/")
        or path.startswith("/api/status/mqtt-test")
        or path.startswith("/api/streams")
    ):
        return ("Forbidden", 403)
    if (
        path.startswith("/api/status/")
        or path.startswith("/api/printers")
        or path.startswith("/api/farm/")
        or path == "/api/schedule"
    ):
        if request.method not in ("GET", "HEAD"):
            return ("Method Not Allowed", 405)
        return None
    if path.startswith("/api/"):
        return None
    if request.method not in ("GET", "HEAD"):
        return ("Method Not Allowed", 405)
    web_root_resolved = WEB_ROOT.resolve()
    rel = path.lstrip("/")
    if rel:
        candidate = (web_root_resolved / rel).resolve()
        if candidate.is_relative_to(web_root_resolved) and candidate.is_file():
            response = send_from_directory(web_root_resolved, rel)
            if candidate.suffix.lower() == ".html":
                response.headers["Cache-Control"] = "no-cache"
            else:
                response.headers["Cache-Control"] = "public, max-age=604800"
            return response
    response = send_from_directory(web_root_resolved, "index.html")
    response.headers["Cache-Control"] = "no-cache"
    return response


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
    return read_printer_config(CONFIG_FILE, max_printers_limit())


def parse_bambu_status(payload):
    """Convert a Bambu MQTT report into the telemetry used by the dashboard.

    X1/H2-series printers send partial (delta) reports between full ones, so a
    field missing from the report is returned as None rather than a default.
    """
    try:
        data = json.loads(payload)
        print_data = data.get("print")
        if not isinstance(print_data, dict) or not print_data:
            return None

        state = print_data.get("gcode_state")
        state = str(state) if state is not None else None
        if "hms" in print_data:
            hms_error = bool(print_data.get("hms"))
        elif "hms_error" in print_data:
            hms_error = bool(print_data.get("hms_error"))
        else:
            hms_error = None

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
            "hms_error": hms_error,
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
    except Exception:
        logger.debug("Ignoring malformed printer telemetry payload")
        return None


def on_connect(client, userdata, flags, result_code):
    printer_id = userdata["printer_id"]
    if result_code != 0:
        code = "authentication_failed" if result_code in (4, 5) else "broker_rejected"
        with status_lock:
            current = printer_status[printer_id]
            current["connected"] = False
            current["connection_code"] = code
        logger.warning("MQTT connection rejected for printer %s (rc=%s)", printer_id, result_code)
        return

    serial = userdata.get("serial", "")
    if not valid_serial(serial):
        with status_lock:
            current = printer_status[printer_id]
            current["connected"] = False
            current["connection_code"] = "missing_serial"
        logger.warning("Printer %s has an invalid serial; skipping report subscription", printer_id)
        return

    with status_lock:
        current = printer_status[printer_id]
        current["connected"] = True
        current["connection_code"] = "subscribing"
        current["subscription_mid"] = None

    try:
        sub_rc, mid = client.subscribe(f"device/{serial}/report")
    except (OSError, ValueError, RuntimeError) as error:
        sub_rc, mid = 1, None
        logger.warning(
            "MQTT subscription error for printer %s (%s)",
            printer_id,
            type(error).__name__,
        )

    if sub_rc != 0:
        with status_lock:
            printer_status[printer_id]["connection_code"] = "subscription_failed"
        logger.warning("MQTT subscription failed for printer %s (rc=%s)", printer_id, sub_rc)
        return

    with status_lock:
        current = printer_status[printer_id]
        current["subscription_mid"] = mid

    try:
        request_p1s_full_status(client, serial=serial, model=userdata["model"])
    except (OSError, ValueError, RuntimeError) as error:
        with status_lock:
            printer_status[printer_id]["connection_code"] = "request_failed"
        logger.warning(
            "Unable to queue initial P1S status refresh for printer %s (%s)",
            printer_id,
            type(error).__name__,
        )


def on_connect_fail(client, userdata):
    printer_id = userdata["printer_id"]
    with status_lock:
        current = printer_status[printer_id]
        current["connected"] = False
        current["connection_code"] = "connection_failed"
    logger.warning("Unable to reach MQTT broker for printer %s", printer_id)


def on_subscribe(client, userdata, mid, granted_qos):
    printer_id = userdata["printer_id"]
    with status_lock:
        current = printer_status[printer_id]
        if mid != current.get("subscription_mid"):
            return
        if not granted_qos or any(qos not in (0, 1, 2) for qos in granted_qos):
            current["connection_code"] = "subscription_failed"
            logger.warning("MQTT subscription rejected for printer %s", printer_id)
        elif current.get("connection_code") == "subscribing":
            current["connection_code"] = "waiting_report"


def _should_enqueue_history_locked(printer_id, telemetry, now_mono=None):
    """Gate high-frequency MQTT packets so unchanged telemetry does not churn SQLite."""
    now = time.monotonic() if now_mono is None else now_mono
    state = str(telemetry.get("print_status") or "").upper()
    active = state in ("RUNNING", "PAUSE")
    progress = telemetry.get("print_progress")
    try:
        progress_key = round(float(progress), 1) if progress is not None else None
    except (TypeError, ValueError):
        progress_key = None
    signature = (
        bool(telemetry.get("connected", False)),
        state,
        str(telemetry.get("print_file") or ""),
        bool(telemetry.get("hms_error", False)),
        progress_key,
    )
    previous = _history_gate.get(printer_id)
    if previous is None:
        _history_gate[printer_id] = (signature, now)
        return True
    prev_sig, last_sent = previous
    if signature != prev_sig:
        _history_gate[printer_id] = (signature, now)
        return True
    default_interval = 60 if active else 300
    raw_interval = (
        getattr(
            history_store,
            "active_sample_seconds" if active else "idle_sample_seconds",
            default_interval,
        )
        if history_store is not None
        else default_interval
    )
    interval = (
        raw_interval
        if isinstance(raw_interval, (int, float)) and not isinstance(raw_interval, bool)
        else default_interval
    )
    if now - last_sent >= max(1, interval):
        _history_gate[printer_id] = (signature, now)
        return True
    return False


def on_message(client, userdata, message):
    global _status_cache_version
    printer_id = userdata["printer_id"]
    status = parse_bambu_status(message.payload)
    if status is None:
        return

    with status_lock:
        current = printer_status[printer_id]
        current["connected"] = True
        current["connection_code"] = "reporting"
        current["last_updated"] = datetime.now(timezone.utc)
        # Merge only the fields present in this report; partial reports must not zero the rest.
        for key in (
            "bed_temp", "bed_target", "nozzle_temp", "nozzle_target",
            "print_progress", "print_time_remaining",
        ):
            if status[key] is not None:
                current[key] = status[key]

        new_state = (status["print_status"] or "").upper()
        if status["hms_error"] is not None:
            current["hms_error"] = status["hms_error"]
        elif new_state in ("RUNNING", "IDLE", "FINISH"):
            current["hms_error"] = False

        if status["print_file"] or new_state in (
            "RUNNING", "PAUSE", "IDLE", "FINISH", "FAILED"
        ):
            if status["print_file"] is not None:
                current["print_file"] = status["print_file"]
            if status["print_status"] is not None:
                current["print_status"] = status["print_status"]
        if status["ams"]:
            current["ams"] = status["ams"]
        _status_cache_version += 1
        should_record = _should_enqueue_history_locked(printer_id, current)
    if should_record:
        record_history(printer_id)


def on_disconnect(client, userdata, result_code):
    global _status_cache_version
    printer_id = userdata["printer_id"]
    with status_lock:
        if printer_id in printer_status:
            printer_status[printer_id]["connected"] = False
            # A disconnect after a rejected CONNACK must retain the actionable cause.
            if printer_status[printer_id].get("connection_code") not in (
                "authentication_failed", "broker_rejected",
            ):
                printer_status[printer_id]["connection_code"] = "disconnected"
            _history_gate.pop(printer_id, None)
        _status_cache_version += 1
    record_history(printer_id)


def connect_printer_mqtt(printer):
    printer_id = printer["id"]
    raw_serial = printer.get("serial")
    serial = raw_serial.strip() if isinstance(raw_serial, str) else ""
    if not serial or not valid_serial(serial):
        code = "missing_serial" if not serial else "invalid_serial"
        with status_lock:
            printer_status[printer_id] = {
                "connected": False,
                "connection_code": code,
                "print_status": "offline",
                "ams": [],
                "last_updated": None,
            }
        logger.warning("Printer %s has a %s", printer_id, code.replace("_", " "))
        return

    with status_lock:
        printer_status[printer_id] = {
            "connected": False,
            "connection_code": "connecting",
            "print_status": "offline",
            "ams": [],
            "last_updated": None,
        }
    try:
        client = mqtt.Client(
            client_id=f"clue_print_ro_{printer_id}",
            userdata={
                "printer_id": printer_id,
                "serial": serial,
                "model": printer.get("model", ""),
            },
        )
        client.username_pw_set("bblp", printer["access_code"])
        tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        tls_context.check_hostname = False
        tls_context.verify_mode = ssl.CERT_NONE
        client.tls_set_context(tls_context)
        client.on_connect = on_connect
        client.on_connect_fail = on_connect_fail
        client.on_subscribe = on_subscribe
        client.on_message = on_message
        client.on_disconnect = on_disconnect
        client.reconnect_delay_set(min_delay=1, max_delay=60)
        client.connect_async(printer["ip"], 8883, 60)
        client.loop_start()
        mqtt_clients[printer_id] = client
    except (OSError, ValueError, RuntimeError) as error:
        with status_lock:
            printer_status[printer_id]["connection_code"] = "connection_failed"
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
    global history_store, maintenance_store, printer_configs
    global stage2_store, stage2_sync_stop, snapshot_worker
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    camera_setting = os.environ.get("ENABLE_CAMERA_SNAPSHOTS", "false").strip().lower()
    if camera_setting not in ("true", "false"):
        raise ValueError("ENABLE_CAMERA_SNAPSHOTS must be true or false")
    printer_configs = load_config()
    install_log_redaction(printer_configs)
    _install_waitress_log_redaction(printer_configs)

    history_db_path = os.environ.get("HISTORY_DB_PATH", "/app/data/history.sqlite3")
    maintenance_db_path = os.environ.get("MAINTENANCE_DB_PATH", "/app/data/maintenance.sqlite3")
    stage2_db_path = os.environ.get("STAGE2_DB_PATH", "/app/data/stage2_cache.sqlite3")
    photo_db_path = os.environ.get("PHOTO_DB_PATH", "/app/data/completion_photos.sqlite3")

    history_store = HistoryStore(
        db_path=history_db_path,
        active_sample_seconds=os.environ.get("HISTORY_ACTIVE_SAMPLE_SECONDS", "60"),
        idle_sample_seconds=os.environ.get("HISTORY_IDLE_SAMPLE_SECONDS", "300"),
        sample_retention_days=os.environ.get("HISTORY_SAMPLE_RETENTION_DAYS", "90"),
        event_retention_days=os.environ.get("HISTORY_EVENT_RETENTION_DAYS", "365"),
    )
    if not history_store.start():
        logger.error("Historical storage is unavailable; live status will continue")

    maintenance_store = MaintenanceStore(maintenance_db_path)
    try:
        maintenance_store.initialize()
    except (OSError, sqlite3.Error) as error:
        logger.error(
            "Maintenance storage unavailable (%s); Down tracking disabled",
            type(error).__name__,
        )
        maintenance_store = None

    stage2_store = Stage2Store(stage2_db_path)
    try:
        stage2_store.initialize()
    except (OSError, sqlite3.Error) as error:
        logger.error(
            "Stage 2 cache unavailable (%s); live status will continue",
            type(error).__name__,
        )
        stage2_store = None
    if stage2_store is not None and (
        os.environ.get("DRIVE_PRINT_DB_SHEET_ID")
        or (
            os.environ.get("ASANA_PROJECT_GID")
            and os.environ.get("ASANA_READ_PAT")
        )
    ):
        _, stage2_sync_stop = start_stage2_sync(stage2_store)

    snapshot_worker = None
    if camera_setting == "true":
        completion_photos = CompletionPhotoStore(
            history_db_path, photo_db_path=photo_db_path
        )
        completion_photos.initialize()
        snapshot_worker = SnapshotWorker(
            printer_configs, _dashboard_status, completion_store=completion_photos
        )


def connect_configured_printers():
    for printer in printer_configs:
        connect_printer_mqtt(printer)


def _dashboard_status(printer, include_snapshot=True, maint_snapshot=None):
    printer_id = printer["id"]
    with status_lock:
        telemetry = dict(printer_status.get(printer_id, {}))

    last_updated = telemetry.get("last_updated")
    heartbeat_fresh = (
        last_updated is None
        or (datetime.now(timezone.utc) - last_updated).total_seconds() <= 120
    )
    online = bool(telemetry.get("connected", False) and heartbeat_fresh)
    raw_state = str(telemetry.get("print_status", "offline")).upper()
    state = {
        "RUNNING": "printing",
        "PAUSE": "paused",
        "FINISH": "finished",
        "FAILED": "error",
        "IDLE": "idle",
    }.get(raw_state, "offline" if not online else "idle")
    if online and telemetry.get("hms_error"):
        state = "hms_error"
    remaining = telemetry.get("print_time_remaining", 0)
    try:
        remaining = max(0, int(remaining))
    except (TypeError, ValueError):
        remaining = 0

    eta = None
    if last_updated and remaining:
        eta = (last_updated + timedelta(minutes=remaining)).isoformat()

    if maint_snapshot is not None:
        maint = maint_snapshot.get(
            printer_id, {"is_down": False, "reason": "", "updated_at": None}
        )
    elif maintenance_store is not None:
        maint = maintenance_store.get(printer_id)
    else:
        maint = {"is_down": False, "reason": "", "updated_at": None}
    is_down = bool(maint.get("is_down", False))
    down_reason = maint.get("reason", "") if is_down else ""
    down_since = maint.get("updated_at") if is_down else None

    explicit_location = str(printer.get("location") or "").strip()
    if explicit_location:
        location = explicit_location
    else:
        ip = str(printer.get("ip", ""))
        octets = ip.split(".")
        location = f"Subnet {octets[0]}.{octets[1]}.{octets[2]}.x" if len(octets) == 4 else "LAN"

    raw = {
        "id": printer_id,
        "name": printer["name"],
        "model": printer["model"],
        "online": online,
        "is_down": is_down,
        "down_reason": down_reason,
        "down_since": down_since,
        "location": location,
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
        "connection": connection_diagnostic(telemetry, printer["model"]),
    }
    safe = sanitize_printer_status(
        raw, secrets=(printer.get("access_code", ""), printer.get("serial", ""))
    )
    if include_snapshot:
        if snapshot_worker is not None:
            metadata = snapshot_worker.metadata(printer_id, safe)
            safe["snapshot"] = {"enabled": True, **metadata}
            safe["snapshot_url"] = f"/api/printers/{printer_id}/snapshot.jpg"
        else:
            safe["snapshot"] = {"enabled": False, "available": False}
    return safe


def record_history(printer_id):
    if history_store is None:
        return
    printer = next(
        (configured for configured in printer_configs if configured["id"] == printer_id),
        None,
    )
    if printer is None:
        return
    history_store.submit(_dashboard_status(printer, include_snapshot=False))


def _fleet_status_fingerprint(maint_snapshot):
    """Fast in-memory state signature to avoid redundant serialization across polling clients."""
    with status_lock:
        version = _status_cache_version
        rows = []
        for printer in printer_configs:
            pid = printer["id"]
            t = printer_status.get(pid) or {}
            rows.append((
                pid,
                printer.get("name"),
                printer.get("model"),
                bool(t.get("connected", False)),
                t.get("connection_code"),
                t.get("print_status"),
                t.get("print_file"),
                t.get("print_progress"),
                t.get("print_time_remaining"),
                t.get("nozzle_temp"),
                t.get("nozzle_target"),
                t.get("bed_temp"),
                t.get("bed_target"),
                t.get("hms_error"),
                t.get("last_updated"),
                len(t.get("ams") or ()),
            ))
    maint_sig = tuple(
        (pid, bool(entry.get("is_down")), entry.get("reason", ""), entry.get("updated_at"))
        for pid, entry in sorted(maint_snapshot.items())
    )
    return (version, tuple(rows), maint_sig)


@app.get("/api/status/printers")
def get_all_status():
    maint_snapshot = (
        maintenance_store.snapshot() if maintenance_store is not None else {}
    )
    now = time.monotonic()
    body = None
    etag = None

    if snapshot_worker is None and STATUS_CACHE_TTL_SECONDS > 0:
        cache_key = _fleet_status_fingerprint(maint_snapshot)
        with status_lock:
            if (
                _status_response_cache["key"] == cache_key
                and (now - _status_response_cache["built_at"]) < STATUS_CACHE_TTL_SECONDS
            ):
                body = _status_response_cache["body"]
                etag = _status_response_cache["etag"]
        if body is None:
            payload = [
                _dashboard_status(printer, maint_snapshot=maint_snapshot)
                for printer in printer_configs
            ]
            body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            etag = hashlib.sha256(body).hexdigest()[:24]
            with status_lock:
                _status_response_cache["key"] = cache_key
                _status_response_cache["body"] = body
                _status_response_cache["etag"] = etag
                _status_response_cache["built_at"] = now
    else:
        payload = [
            _dashboard_status(printer, maint_snapshot=maint_snapshot)
            for printer in printer_configs
        ]
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        etag = hashlib.sha256(body).hexdigest()[:24]

    response = Response(body, content_type="application/json")
    response.set_etag(etag)
    response.headers["Cache-Control"] = "private, no-cache"
    response.make_conditional(request)
    return response


@app.get("/api/status/printers/<int:printer_id>")
def get_printer_status(printer_id):
    for printer in printer_configs:
        if printer["id"] == printer_id:
            return jsonify(_dashboard_status(printer))
    return jsonify({"error": "Printer not found"}), 404


def main():
    previous_handler = signal.signal(signal.SIGTERM, _shutdown_signal)
    try:
        initialize_status_api()
        Thread(
            target=connect_configured_printers,
            name="mqtt-connect",
            daemon=True,
        ).start()
        if snapshot_worker is not None:
            snapshot_worker.start()
        listen_port = int(os.environ.get("CLUE_PRINT_PORT", str(SERVER_PORT)))
        serve(
            app,
            host=SERVER_HOST,
            port=listen_port,
            threads=SERVER_THREADS,
            ident=None,
            expose_tracebacks=False,
        )
    finally:
        if snapshot_worker is not None:
            snapshot_worker.stop()
        if stage2_sync_stop is not None:
            stage2_sync_stop.set()
        for client in list(mqtt_clients.values()):
            client.loop_stop()
            client.disconnect()
        if history_store is not None:
            history_store.close()
        signal.signal(signal.SIGTERM, previous_handler)


def _shutdown_signal(_signum, _frame):
    raise SystemExit(0)


if __name__ == "__main__":
    main()
