"""Internal SQLite store and CLI for printer Down/Active maintenance tracking.

This store is the sole source of truth for whether a printer is marked Down
for maintenance. It never sends MQTT commands or modifies config/printers.json.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import sys
from threading import RLock


DEFAULT_DB_PATH = "/app/data/maintenance.sqlite3"
MAX_REASON_LENGTH = 160
VALID_SOURCES = frozenset({"web_admin", "console", "admin"})

SCHEMA = """
CREATE TABLE IF NOT EXISTS printer_maintenance (
    printer_id INTEGER PRIMARY KEY,
    is_down INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL DEFAULT 'admin'
);

CREATE TABLE IF NOT EXISTS printer_maintenance_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    printer_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    occurred_at TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'admin'
);
CREATE INDEX IF NOT EXISTS idx_printer_maintenance_log_time
    ON printer_maintenance_log(occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_printer_maintenance_log_printer
    ON printer_maintenance_log(printer_id, occurred_at DESC, id DESC);
"""


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sanitize_reason(value):
    """Strip control characters and enforce a bounded maintenance note length."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("reason must be text")
    cleaned = "".join(
        " " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in value
    ).strip()
    if len(cleaned) > MAX_REASON_LENGTH:
        raise ValueError(f"reason must be {MAX_REASON_LENGTH} characters or fewer")
    return cleaned


class MaintenanceStore:
    """Thread-safe SQLite store with automatic reload for out-of-process CLI edits."""

    def __init__(self, db_path=None):
        self.db_path = str(
            db_path or os.environ.get("MAINTENANCE_DB_PATH", DEFAULT_DB_PATH)
        )
        self._lock = RLock()
        self._cache = {}
        self._file_stamp = None
        self._initialized = False

    def _connect(self):
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def _current_stamp(self):
        stamps = []
        for suffix in ("", "-wal"):
            path = Path(f"{self.db_path}{suffix}")
            try:
                stat = path.stat()
                stamps.append((stat.st_ino, stat.st_mtime_ns, stat.st_size))
            except OSError:
                stamps.append(None)
        return tuple(stamps)

    def initialize(self):
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            with closing(self._connect()) as connection, connection:
                connection.execute("PRAGMA auto_vacuum = INCREMENTAL")
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute("PRAGMA synchronous = NORMAL")
                connection.executescript(SCHEMA)
            self._initialized = True
            self._reload_locked()

    def _reload_locked(self):
        if not self._initialized:
            return
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT printer_id, is_down, reason, updated_at, updated_by "
                "FROM printer_maintenance"
            ).fetchall()
        self._cache = {
            int(row["printer_id"]): {
                "printer_id": int(row["printer_id"]),
                "is_down": bool(row["is_down"]),
                "reason": row["reason"] or "",
                "updated_at": row["updated_at"],
                "updated_by": row["updated_by"] or "admin",
            }
            for row in rows
        }
        self._file_stamp = self._current_stamp()

    def _ensure_fresh_locked(self):
        if not self._initialized:
            return
        stamp = self._current_stamp()
        if stamp != self._file_stamp:
            self._reload_locked()

    def snapshot(self):
        with self._lock:
            self._ensure_fresh_locked()
            return {pid: dict(entry) for pid, entry in self._cache.items()}

    def get(self, printer_id):
        try:
            pid = int(printer_id)
        except (TypeError, ValueError):
            return {"printer_id": printer_id, "is_down": False, "reason": "", "updated_at": None, "updated_by": None}
        with self._lock:
            self._ensure_fresh_locked()
            entry = self._cache.get(pid)
            if entry:
                return dict(entry)
        return {
            "printer_id": pid,
            "is_down": False,
            "reason": "",
            "updated_at": None,
            "updated_by": None,
        }

    def set_status(self, printer_id, is_down, reason="", source="web_admin"):
        try:
            pid = int(printer_id)
        except (TypeError, ValueError):
            raise ValueError("printer_id must be a positive integer") from None
        if pid < 1:
            raise ValueError("printer_id must be a positive integer")
        if not isinstance(is_down, bool):
            raise ValueError("is_down must be true or false")
        cleaned_reason = sanitize_reason(reason)
        safe_source = source if source in VALID_SOURCES else "admin"
        now = _utc_now()
        action = "marked_down" if is_down else "marked_active"

        with self._lock:
            if not self._initialized:
                self.initialize()
            with closing(self._connect()) as connection, connection:
                connection.execute(
                    "INSERT INTO printer_maintenance "
                    "(printer_id, is_down, reason, updated_at, updated_by) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(printer_id) DO UPDATE SET "
                    "is_down = excluded.is_down, "
                    "reason = excluded.reason, "
                    "updated_at = excluded.updated_at, "
                    "updated_by = excluded.updated_by",
                    (pid, 1 if is_down else 0, cleaned_reason, now, safe_source),
                )
                connection.execute(
                    "INSERT INTO printer_maintenance_log "
                    "(printer_id, action, reason, occurred_at, source) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (pid, action, cleaned_reason, now, safe_source),
                )
            self._reload_locked()
            return dict(self._cache[pid])

    def recent_log(self, limit=50, printer_id=None):
        try:
            bounded_limit = max(1, min(int(limit), 200))
        except (TypeError, ValueError):
            raise ValueError("limit must be an integer between 1 and 200") from None
        params = []
        where = ""
        if printer_id is not None:
            try:
                pid = int(printer_id)
            except (TypeError, ValueError):
                raise ValueError("printer_id must be a positive integer") from None
            if pid < 1:
                raise ValueError("printer_id must be a positive integer")
            where = "WHERE printer_id = ?"
            params.append(pid)
        params.append(bounded_limit)
        with self._lock:
            if not self._initialized:
                return []
            with closing(self._connect()) as connection:
                rows = connection.execute(
                    f"SELECT id, printer_id, action, reason, occurred_at, source "
                    f"FROM printer_maintenance_log {where} "
                    f"ORDER BY occurred_at DESC, id DESC LIMIT ?",
                    params,
                ).fetchall()
        return [dict(row) for row in rows]


def _cli(argv=None):
    parser = argparse.ArgumentParser(
        prog="python3 -m app.maintenance_store",
        description="Manage Clue-Print internal Down/Active printer maintenance tracking.",
    )
    parser.add_argument(
        "--db",
        default=os.environ.get("MAINTENANCE_DB_PATH", DEFAULT_DB_PATH),
        help="Path to maintenance SQLite database.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("list", help="List printers currently marked Down.")

    down_p = subparsers.add_parser("set-down", help="Mark a printer Down for maintenance.")
    down_p.add_argument("printer_id", type=int, help="Numeric printer ID.")
    down_p.add_argument("--reason", default="", help="Optional short maintenance note.")

    active_p = subparsers.add_parser("set-active", help="Mark a printer Active again.")
    active_p.add_argument("printer_id", type=int, help="Numeric printer ID.")
    active_p.add_argument("--reason", default="", help="Optional resolution note.")

    log_p = subparsers.add_parser("log", help="Show recent maintenance state changes.")
    log_p.add_argument("--limit", type=int, default=20, help="Maximum entries (1-200).")
    log_p.add_argument("--printer-id", type=int, default=None, help="Filter by printer ID.")

    args = parser.parse_args(argv)
    store = MaintenanceStore(args.db)
    store.initialize()

    try:
        if args.command == "list":
            down = [
                item for item in sorted(store.snapshot().values(), key=lambda x: x["printer_id"])
                if item["is_down"]
            ]
            if not down:
                print("No printers are currently marked Down.")
                return 0
            for item in down:
                note = f" — {item['reason']}" if item["reason"] else ""
                print(
                    f"Printer {item['printer_id']}: DOWN since {item['updated_at']} "
                    f"({item['updated_by']}){note}"
                )
            return 0

        if args.command == "set-down":
            record = store.set_status(
                args.printer_id, True, reason=args.reason, source="console"
            )
            note = f" ({record['reason']})" if record["reason"] else ""
            print(f"Printer {record['printer_id']} marked DOWN at {record['updated_at']}{note}.")
            return 0

        if args.command == "set-active":
            record = store.set_status(
                args.printer_id, False, reason=args.reason, source="console"
            )
            note = f" ({record['reason']})" if record["reason"] else ""
            print(f"Printer {record['printer_id']} marked ACTIVE at {record['updated_at']}{note}.")
            return 0

        if args.command == "log":
            entries = store.recent_log(limit=args.limit, printer_id=args.printer_id)
            if not entries:
                print("No maintenance log entries recorded.")
                return 0
            for entry in entries:
                note = f" — {entry['reason']}" if entry["reason"] else ""
                print(
                    f"{entry['occurred_at']} | printer {entry['printer_id']} | "
                    f"{entry['action']} ({entry['source']}){note}"
                )
            return 0
    except ValueError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
