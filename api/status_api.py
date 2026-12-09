#!/usr/bin/env python3
"""Read-only status API for the Bambu farm dashboard."""

import csv
import io
import json
import logging
import os
import signal
import ssl
import sqlite3
from threading import RLock, Thread
from datetime import datetime, timedelta, timezone

import paho.mqtt.client as mqtt
from flask import Flask, Response, jsonify, request

from app.history_store import HistoryStore
from app.log_sanitizer import install_log_redaction
from app.mqtt_pushall import request_p1s_full_status
from app.status_serializer import sanitize_printer_status
from app.sheet_sync import start_background_sync, SheetStatusStore
from app.stage2_sync import Stage2Store, start_stage2_sync
from app.schedule_view import build_schedule_view
from app.snapshot_worker import SnapshotWorker
from app.completion_photos import CompletionPhotoStore
from app.bambu_camera import CameraError

app = Flask(__name__)
logger = logging.getLogger("flask.app")

CONFIG_FILE = "/app/config/printers.json"
EXAMPLE_CONFIG_FILE = "/app/config/printers.example.json"
printer_configs = []
printer_status = {}
mqtt_clients = {}
status_lock = RLock()
history_store = None
sheet_status_store = SheetStatusStore()
sheet_sync_stop = None
stage2_store = None
stage2_sync_stop = None
snapshot_worker = None
MAX_HISTORY_EXPORT_ROWS = 10000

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
    config_path = CONFIG_FILE if os.path.isfile(CONFIG_FILE) else EXAMPLE_CONFIG_FILE
    with open(config_path, encoding="utf-8") as config_file:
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
            "hms_error": bool(print_data.get("hms") or print_data.get("hms_error")),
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
        if status["hms_error"]:
            current["hms_error"] = True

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


def initialize_status_api():
    global history_store, printer_configs, sheet_sync_stop
    global stage2_store, stage2_sync_stop
    global snapshot_worker
    camera_setting = os.environ.get("ENABLE_CAMERA_SNAPSHOTS", "false").strip().lower()
    if camera_setting not in ("true", "false"):
        raise ValueError("ENABLE_CAMERA_SNAPSHOTS must be true or false")
    printer_configs = load_config()
    install_log_redaction(printer_configs)
    history_store = HistoryStore(
        db_path=os.environ.get("HISTORY_DB_PATH", "/app/data/history.sqlite3"),
        active_sample_seconds=os.environ.get("HISTORY_ACTIVE_SAMPLE_SECONDS", "60"),
        idle_sample_seconds=os.environ.get("HISTORY_IDLE_SAMPLE_SECONDS", "300"),
        sample_retention_days=os.environ.get("HISTORY_SAMPLE_RETENTION_DAYS", "90"),
        event_retention_days=os.environ.get("HISTORY_EVENT_RETENTION_DAYS", "365"),
    )
    if not history_store.start():
        logger.error("Historical storage is unavailable; live status will continue")
    if os.environ.get("ACTIVE_DOWN_SHEET_ID"):
        _, _, sheet_sync_stop = start_background_sync(sheet_status_store)
    stage2_store = Stage2Store(
        os.environ.get("HISTORY_DB_PATH", "/app/data/history.sqlite3")
    )
    stage2_store.initialize()
    if (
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
            os.environ.get("HISTORY_DB_PATH", "/app/data/history.sqlite3")
        )
        completion_photos.initialize()
        snapshot_worker = SnapshotWorker(
            printer_configs, _dashboard_status, completion_store=completion_photos
        )


def connect_configured_printers():
    for printer in printer_configs:
        connect_printer_mqtt(printer)


def _dashboard_status(printer):
    printer_id = printer["id"]
    with status_lock:
        telemetry = dict(printer_status.get(printer_id, {}))

    last_updated = telemetry.get("last_updated")
    heartbeat_fresh = bool(
        last_updated
        and (datetime.now(timezone.utc) - last_updated).total_seconds() <= 120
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

    sheet_status = sheet_status_store.snapshot()
    sheet_entry = sheet_status.get(str(printer_id).lower()) or sheet_status.get(
        "".join(ch for ch in str(printer["name"]).lower() if ch.isalnum())
    )
    is_down = bool(sheet_entry and sheet_entry.get("is_down"))

    ip = str(printer.get("ip", ""))
    octets = ip.split(".")
    location = "Unknown"
    if len(octets) == 4:
        subnet = octets[2] if octets[:2] == ["192", "168"] else octets[0]
        location = {
            "1": "Default",
            "2": "Main",
            "6": "Print Farm",
        }.get(subnet, "Other")

    raw = {
        "id": printer_id,
        "name": printer["name"],
        "model": printer["model"],
        "online": online,
        "is_down": is_down,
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
    }
    raw = sanitize_printer_status(
        raw, secrets=(printer.get("access_code", ""), printer.get("serial", ""))
    )
    if snapshot_worker is not None:
        metadata = snapshot_worker.metadata(printer_id, raw)
        raw["snapshot"] = {"enabled": True, **metadata}
        raw["snapshot_url"] = f"/api/printers/{printer_id}/snapshot.jpg"
    else:
        raw["snapshot"] = {"enabled": False, "available": False}
    return raw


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
    return jsonify([_dashboard_status(printer) for printer in printer_configs])


@app.get("/api/status/printers/<int:printer_id>")
def get_printer_status(printer_id):
    for printer in printer_configs:
        if printer["id"] == printer_id:
            return jsonify(_dashboard_status(printer))
    return jsonify({"error": "Printer not found"}), 404


@app.get("/api/printers")
def get_printer_tiles():
    group_by = request.args.get("group_by", "model").strip().lower()
    if group_by not in ("model", "location"):
        return jsonify({"error": "group_by must be model or location"}), 400
    printers = [_dashboard_status(printer) for printer in printer_configs]
    groups = {}
    for printer in printers:
        key = printer.get("model") if group_by == "model" else printer.get("location", "Unknown")
        key = str(key or "Unknown")
        groups.setdefault(key, []).append(printer)
    result = [
        {"key": key, "printers": sorted(value, key=lambda item: str(item["name"]).lower())}
        for key, value in sorted(groups.items(), key=lambda item: item[0].lower())
    ]
    return jsonify({"group_by": group_by, "groups": result})


@app.get("/api/printers/<int:printer_id>/snapshot.jpg")
def get_printer_snapshot(printer_id):
    if snapshot_worker is None:
        return jsonify({"error": "Camera snapshots are disabled"}), 404
    printer = next((item for item in printer_configs if item["id"] == printer_id), None)
    if printer is None:
        return jsonify({"error": "Printer not found"}), 404
    status = _dashboard_status(printer)
    try:
        image = snapshot_worker.image_for(printer_id, status)
    except CameraError:
        logger.error("Completion photo unavailable for printer %s", printer_id)
        return jsonify({"error": "Completion photo storage unavailable"}), 503
    if image is None:
        return jsonify({"error": "No camera snapshot has been captured yet"}), 404
    age = max(0, int((datetime.now(timezone.utc) - image.captured_at).total_seconds()))
    metadata = status["snapshot"]
    response = Response(image.jpeg, content_type="image/jpeg")
    response.set_etag(image.etag)
    response.headers["Cache-Control"] = "private, no-cache"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Snapshot-Age-Seconds"] = str(age)
    response.headers["X-Snapshot-Stale"] = "true" if metadata["stale"] else "false"
    response.make_conditional(request)
    return response


@app.get("/api/farm/summary")
def get_farm_summary():
    printers = []
    for printer in printer_configs:
        status = _dashboard_status(printer)
        if not status.get("is_down"):
            printers.append(status)
    counts = {"printing": 0, "idle": 0, "offline": 0, "error": 0}
    finishing = []
    for printer in printers:
        state = printer["state"]
        if state in counts:
            counts[state] += 1
        elif state in ("paused", "finished", "hms_error"):
            if state in ("hms_error",):
                counts["error"] += 1
        remaining = printer.get("remaining_mins")
        try:
            remaining = int(remaining)
        except (TypeError, ValueError):
            remaining = 0
        if state in ("printing", "paused") and 0 < remaining <= 60:
            finishing.append({
                "printer_id": printer["id"],
                "name": printer["name"],
                "job_name": printer.get("job_name", ""),
                "remaining_minutes": remaining,
                "eta": printer.get("eta"),
            })
    finishing.sort(key=lambda item: (item["remaining_minutes"], item["name"].lower()))
    return jsonify({
        "counts": counts,
        "printing": counts["printing"],
        "idle": counts["idle"],
        "offline": counts["offline"],
        "error": counts["error"],
        "finishing_next_hour": finishing,
    })


@app.get("/api/schedule")
def get_schedule():
    if stage2_store is None:
        return jsonify({"error": "Schedule data is unavailable"}), 503
    raw_days = request.args.get("days", "7")
    try:
        horizon_days = int(raw_days)
    except ValueError:
        return jsonify({"error": "days must be an integer from 1 to 14"}), 400
    if not 1 <= horizon_days <= 14:
        return jsonify({"error": "days must be an integer from 1 to 14"}), 400
    with status_lock:
        live_status = {key: dict(value) for key, value in printer_status.items()}
    try:
        payload = build_schedule_view(
            stage2_store.db_path,
            printer_configs,
            live_status,
            horizon_days=horizon_days,
        )
    except (OSError, sqlite3.Error) as error:
        logger.error("Unable to read schedule cache: %s", type(error).__name__)
        return jsonify({"error": "Schedule data is unavailable"}), 503
    return jsonify(payload)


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
        app.run(host="0.0.0.0", port=5001, debug=False, threaded=True)
    finally:
        if snapshot_worker is not None:
            snapshot_worker.stop()
        for event in (sheet_sync_stop, stage2_sync_stop):
            if event is not None:
                event.set()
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
