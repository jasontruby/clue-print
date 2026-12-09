"""Read-only grouped printer, farm summary, schedule, sync health, and snapshot routes."""
from datetime import datetime, timezone
import logging
import sqlite3

from flask import Response, jsonify, request

from app.bambu_camera import CameraError
from app.schedule_view import build_schedule_view


logger = logging.getLogger("flask.app")


def register_farm_routes(app, status_module):
    @app.get("/api/printers")
    def get_printer_tiles():
        group_by = request.args.get("group_by", "model").strip().lower()
        if group_by not in ("model", "location"):
            return jsonify({"error": "group_by must be model or location"}), 400
        maint_snapshot = (
            status_module.maintenance_store.snapshot()
            if status_module.maintenance_store is not None
            else {}
        )
        printers = [
            status_module._dashboard_status(printer, maint_snapshot=maint_snapshot)
            for printer in status_module.printer_configs
        ]
        groups = {}
        for printer in printers:
            key = (
                printer.get("model")
                if group_by == "model"
                else printer.get("location", "Unknown")
            )
            key = str(key or "Unknown")
            groups.setdefault(key, []).append(printer)
        result = [
            {
                "key": key,
                "printers": sorted(value, key=lambda item: str(item["name"]).lower()),
            }
            for key, value in sorted(groups.items(), key=lambda item: item[0].lower())
        ]
        return jsonify({"group_by": group_by, "groups": result})

    @app.get("/api/printers/<int:printer_id>/snapshot.jpg")
    def get_printer_snapshot(printer_id):
        worker = status_module.snapshot_worker
        if worker is None:
            return jsonify({"error": "Camera snapshots are disabled"}), 404
        printer = next(
            (item for item in status_module.printer_configs if item["id"] == printer_id),
            None,
        )
        if printer is None:
            return jsonify({"error": "Printer not found"}), 404
        status = status_module._dashboard_status(printer)
        try:
            image = worker.image_for(printer_id, status)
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
        maint_snapshot = (
            status_module.maintenance_store.snapshot()
            if status_module.maintenance_store is not None
            else {}
        )
        printers = []
        for printer in status_module.printer_configs:
            status = status_module._dashboard_status(
                printer, include_snapshot=False, maint_snapshot=maint_snapshot
            )
            if not status.get("is_down"):
                printers.append(status)
        counts = {"printing": 0, "idle": 0, "offline": 0, "error": 0}
        finishing = []
        for printer in printers:
            state = printer["state"]
            if state in counts:
                counts[state] += 1
            elif state == "hms_error":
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

    @app.get("/api/status/sync/health")
    def get_sync_health():
        stage2 = status_module.stage2_store
        if stage2 is None:
            return jsonify({"available": False, "drive": None, "asana": None}), 503
        health = stage2.sync_health()
        return jsonify({"available": True, **health})

    @app.get("/api/schedule")
    def get_schedule():
        stage2 = status_module.stage2_store
        if stage2 is None:
            return jsonify({"error": "Schedule data is unavailable"}), 503
        raw_days = request.args.get("days", "7")
        try:
            horizon_days = int(raw_days)
        except ValueError:
            return jsonify({"error": "days must be an integer from 1 to 14"}), 400
        if not 1 <= horizon_days <= 14:
            return jsonify({"error": "days must be an integer from 1 to 14"}), 400
        with status_module.status_lock:
            live_status = {
                key: dict(value) for key, value in status_module.printer_status.items()
            }
        maint_snapshot = (
            status_module.maintenance_store.snapshot()
            if status_module.maintenance_store is not None
            else {}
        )
        printers_with_down = [
            {
                **printer,
                "is_down": bool(
                    maint_snapshot.get(printer["id"], {}).get("is_down", False)
                ),
            }
            for printer in status_module.printer_configs
        ]
        try:
            payload = build_schedule_view(
                stage2.db_path,
                printers_with_down,
                live_status,
                horizon_days=horizon_days,
            )
        except (OSError, sqlite3.Error) as error:
            logger.error("Unable to read schedule cache: %s", type(error).__name__)
            return jsonify({"error": "Schedule data is unavailable"}), 503
        payload["sync_health"] = stage2.sync_health()
        return jsonify(payload)
