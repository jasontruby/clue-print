"""GET-only history query, sample timeline, health, and formula-safe CSV routes."""
import csv
from datetime import datetime, timedelta, timezone
import io
import logging
import sqlite3

from flask import Response, jsonify, request


logger = logging.getLogger("flask.app")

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

VALID_OUTCOMES = frozenset({
    "in_progress", "completed", "failed", "stopped", "interrupted", "replaced",
})
VALID_EVENT_TYPES = frozenset({
    "online", "offline", "print_started", "paused", "resumed",
    "print_completed", "print_failed", "print_stopped",
    "print_interrupted", "state_changed",
})
VALID_STATES = frozenset({
    "printing", "paused", "finished", "error", "idle", "offline",
})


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


def register_history_routes(app, status_module):
    def _unavailable():
        store = status_module.history_store
        if store is None or not store.healthy:
            return jsonify({"error": "History storage is unavailable"}), 503
        return None

    @app.get("/api/status/history/health")
    def get_history_health():
        store = status_module.history_store
        if store is None:
            return jsonify({"available": False}), 503
        health = store.health()
        return jsonify(health), 200 if health["available"] else 503

    @app.get("/api/status/history/runs")
    def get_history_runs():
        unavailable = _unavailable()
        if unavailable:
            return unavailable
        try:
            printer_id = request.args.get("printer_id")
            if printer_id is not None:
                printer_id = int(printer_id)
                if printer_id < 1:
                    raise ValueError("printer_id must be positive")
            outcome = request.args.get("outcome")
            if outcome and outcome not in VALID_OUTCOMES:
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
            result = status_module.history_store.list_runs(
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
        unavailable = _unavailable()
        if unavailable:
            return unavailable
        try:
            samples = status_module.history_store.list_samples(run_id, limit=500)
        except (OSError, sqlite3.Error, ValueError):
            logger.error("History sample query failed")
            return jsonify({"error": "History query failed"}), 503
        return jsonify({"items": samples, "limit": 500})

    @app.get("/api/status/history/events")
    def get_history_events():
        unavailable = _unavailable()
        if unavailable:
            return unavailable
        try:
            printer_id = request.args.get("printer_id")
            if printer_id is not None:
                printer_id = int(printer_id)
                if printer_id < 1:
                    raise ValueError("printer_id must be positive")
            event_type = request.args.get("type")
            if event_type and event_type not in VALID_EVENT_TYPES:
                raise ValueError("type is invalid")
            state = request.args.get("state")
            if state and state not in VALID_STATES:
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
            result = status_module.history_store.list_events(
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
        unavailable = _unavailable()
        if unavailable:
            return unavailable
        kind = request.args.get("kind", "runs")
        if kind not in {"runs", "events"}:
            return jsonify({"error": "kind must be runs or events"}), 400
        max_rows = status_module.MAX_HISTORY_EXPORT_ROWS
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
                if outcome and outcome not in VALID_OUTCOMES:
                    raise ValueError("outcome is invalid")
                result = status_module.history_store.list_runs(
                    printer_id=printer_id,
                    outcome=outcome,
                    query=query,
                    start_at=start_at,
                    end_at=end_at,
                    limit=max_rows + 1,
                    offset=0,
                )
                columns = RUN_EXPORT_COLUMNS
            else:
                if request.args.get("outcome"):
                    raise ValueError("outcome filter applies only to runs")
                event_type = request.args.get("type")
                if event_type and event_type not in VALID_EVENT_TYPES:
                    raise ValueError("type is invalid")
                state = request.args.get("state")
                if state and state not in VALID_STATES:
                    raise ValueError("state is invalid")
                result = status_module.history_store.list_events(
                    printer_id=printer_id,
                    event_type=event_type,
                    state=state,
                    query=query,
                    start_at=start_at,
                    end_at=end_at,
                    limit=max_rows + 1,
                    offset=0,
                )
                columns = EVENT_EXPORT_COLUMNS
        except ValueError as error:
            return jsonify({"error": str(error)}), 400
        except (OSError, sqlite3.Error):
            logger.error("History export query failed")
            return jsonify({"error": "History export failed"}), 503

        if result["total"] > max_rows:
            return jsonify({
                "error": (
                    f"Export matches more than {max_rows} rows; "
                    "add filters and try again"
                )
            }), 413
        return _history_csv_response(kind, result["items"], columns)
