"""Read-only schedule projection over cached plate tasks and live printer state."""
import sqlite3
from datetime import date, datetime, timedelta

from app.capacity_engine import CapacityEngine, FarmScheduleConfig, PlateTask


def _read_rows(connection, query):
    return [dict(row) for row in connection.execute(query)]


def _parse_day(value):
    try:
        return date.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def _printer_assignment(value, printers):
    key = str(value or "").strip().casefold()
    if not key:
        return None
    for printer in printers:
        if key in (str(printer["id"]).casefold(), str(printer["name"]).strip().casefold()):
            return printer
    return None


def _estimate_hours(task, catalog):
    value = task.get("est_hours")
    if value is None and catalog:
        value = catalog.get("est_hours")
    try:
        hours = float(value)
    except (TypeError, ValueError):
        hours = 1.0
    return hours if hours >= 0 else 1.0


def build_schedule_view(db_path, printers, live_status, now=None, horizon_days=7):
    """Return a JSON-ready schedule using only the local read cache."""
    now = now or datetime.now().astimezone()
    horizon_days = max(1, min(int(horizon_days), 14))
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        task_rows = _read_rows(connection, """
            SELECT a.gid, a.canonical_key, a.name, a.completed, a.due_on,
                   a.gate_due_on, a.est_hours, a.assigned_printer,
                   a.permalink_url, a.synced_at,
                   c.game, c.est_hours AS catalog_est_hours
            FROM asana_plate_tasks AS a
            LEFT JOIN print_db_catalog AS c ON c.canonical_key = a.canonical_key
            WHERE a.completed = 0
            ORDER BY a.gate_due_on IS NULL, a.gate_due_on, a.due_on IS NULL,
                     a.due_on, a.name COLLATE NOCASE, a.gid
        """)
        unmatched_rows = _read_rows(connection, """
            SELECT raw_name, synced_at FROM print_db_unmatched
            ORDER BY raw_name COLLATE NOCASE
        """)
    finally:
        connection.close()

    active_printers = [printer for printer in printers if not printer.get("is_down")]
    active_ids = {str(printer["id"]) for printer in active_printers}
    assigned_tasks = []
    backlog = []
    tasks_by_gid = {}
    for row in task_rows:
        identity = row.get("canonical_key")
        hours = _estimate_hours(row, {
            "est_hours": row.pop("catalog_est_hours", None),
        })
        due_on = _parse_day(row.get("gate_due_on")) or _parse_day(row.get("due_on"))
        raw_assignment = row.get("assigned_printer")
        matched_printer = _printer_assignment(raw_assignment, printers)
        printer_id = str(matched_printer["id"]) if matched_printer else None
        blocked_reason = None

        if not identity:
            backlog.append({
                "id": row["gid"],
                "name": row["name"],
                "canonical_key": None,
                "estimated_hours": hours,
                "gate_due_on": due_on.isoformat() if due_on else None,
                "permalink_url": row.get("permalink_url"),
                "kind": "unmatched_task",
                "blocked_reason": "Plate name did not match the canonical naming format",
            })
            continue
        if raw_assignment and not matched_printer:
            blocked_reason = "Assigned printer is not in the configured fleet"
        elif matched_printer and (
            matched_printer.get("is_down") or printer_id not in active_ids
        ):
            blocked_reason = "Assigned printer is marked Down"

        task_printer_id = printer_id if not blocked_reason else None
        plate = PlateTask(
            gid=str(row["gid"]),
            name=row["name"],
            game_code=str(row.get("game") or ""),
            est_hours=hours,
            printer_id=task_printer_id,
            gate_due_on=due_on,
        )
        assigned_tasks.append(plate)
        tasks_by_gid[plate.gid] = {
            "id": plate.gid,
            "name": plate.name,
            "canonical_key": identity,
            "estimated_hours": hours,
            "gate_due_on": due_on.isoformat() if due_on else None,
            "permalink_url": row.get("permalink_url"),
            "assigned_printer": raw_assignment,
            "printer_id": printer_id,
            "printer_name": matched_printer.get("name") if matched_printer else None,
            "blocked_reason": blocked_reason,
        }
        if task_printer_id is None:
            backlog.append({
                **tasks_by_gid[plate.gid],
                "kind": "unassigned_task" if not raw_assignment else "blocked_task",
                "blocked_reason": blocked_reason or "No printer assigned",
            })

    engine = CapacityEngine(FarmScheduleConfig())
    live = {}
    for printer in active_printers:
        state = live_status.get(printer["id"], {})
        live[str(printer["id"])] = {
            "status": state.get("print_status"),
            "remaining_minutes": state.get("print_time_remaining"),
        }
    schedules = engine.simulate_assigned_queues(
        now,
        active_ids,
        live,
        assigned_tasks,
    )
    queue_views = []
    for printer in printers:
        printer_id = str(printer["id"])
        scheduled = schedules.get(printer_id, [])
        task_views = []
        for item in scheduled:
            task = tasks_by_gid[item.gid]
            task_views.append({
                **task,
                "start_at": item.start_at.isoformat(),
                "end_at": item.end_at.isoformat(),
                "queue_bucket": (
                    "today" if item.start_at.date() == now.date()
                    else "tomorrow" if item.start_at.date() == now.date() + timedelta(days=1)
                    else "later"
                ),
            })
        queue_views.append({
            "printer_id": printer["id"],
            "printer_name": printer["name"],
            "model": printer.get("model", ""),
            "state": printer.get("state", "unknown"),
            "is_down": bool(printer.get("is_down")),
            "online": bool(printer.get("online")),
            "tasks": task_views,
        })

    capacity = engine.compute_daily_capacity(
        now.date(),
        horizon_days,
        len(active_printers),
        schedules,
    )
    risks = engine.evaluate_gate_risk(
        now,
        len(active_printers),
        assigned_tasks,
        schedules,
    )
    for row in unmatched_rows:
        backlog.append({
            "id": f"drive:{row['raw_name']}",
            "name": row["raw_name"],
            "canonical_key": None,
            "estimated_hours": None,
            "gate_due_on": None,
            "permalink_url": None,
            "kind": "unmatched_catalog",
            "blocked_reason": "Drive print name did not match the canonical naming format",
        })

    return {
        "generated_at": now.isoformat(),
        "horizon_days": horizon_days,
        "active_printer_count": len(active_printers),
        "totals": {
            "open_tasks": len(task_rows),
            "scheduled_tasks": sum(len(items) for items in schedules.values()),
            "backlog_tasks": len(backlog),
            "unmatched_tasks": sum(
                item["kind"] in ("unmatched_task", "unmatched_catalog")
                for item in backlog
            ),
        },
        "capacity": [
            {
                "day": item.day.isoformat(),
                "available_hours": round(item.available_hours, 2),
                "scheduled_hours": round(item.scheduled_hours, 2),
                "remaining_hours": round(item.remaining_hours, 2),
            }
            for item in capacity
        ],
        "gate_risks": [
            {
                "gate_due_on": item.gate_due_on.isoformat(),
                "status": item.status,
                "unassigned_hours": round(item.unassigned_hours, 2),
                "capacity_buffer_hours": round(item.capacity_buffer_hours, 2),
                "late_plate_count": item.late_plate_count,
            }
            for item in risks
        ],
        "queues": queue_views,
        "backlog": backlog,
    }
