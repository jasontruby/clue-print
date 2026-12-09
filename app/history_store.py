"""Persistent, sanitized printer history backed by SQLite."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import logging
import math
import os
from pathlib import Path
from queue import Empty, Full, Queue
import sqlite3
from threading import Event, Lock, Thread


logger = logging.getLogger("api.history")
SCHEMA_VERSION = 1
ACTIVE_STATES = frozenset({"printing", "paused"})
VALID_STATES = frozenset({
    "printing", "paused", "finished", "error", "idle", "offline"
})
QUEUE_STOP = object()

SCHEMA = """
CREATE TABLE IF NOT EXISTS print_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    printer_id INTEGER NOT NULL,
    printer_name TEXT NOT NULL,
    model TEXT NOT NULL,
    job_name TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    outcome TEXT NOT NULL DEFAULT 'in_progress',
    last_progress_pct REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_print_runs_started
    ON print_runs(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_print_runs_printer_started
    ON print_runs(printer_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_print_runs_outcome_started
    ON print_runs(outcome, started_at DESC);

CREATE TABLE IF NOT EXISTS printer_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    printer_id INTEGER NOT NULL,
    printer_name TEXT NOT NULL,
    model TEXT NOT NULL,
    job_run_id INTEGER,
    occurred_at TEXT NOT NULL,
    event_type TEXT NOT NULL,
    state TEXT NOT NULL,
    job_name TEXT NOT NULL,
    progress_pct REAL NOT NULL DEFAULT 0,
    FOREIGN KEY(job_run_id) REFERENCES print_runs(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_printer_events_time
    ON printer_events(occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_printer_events_printer_time
    ON printer_events(printer_id, occurred_at DESC);

CREATE TABLE IF NOT EXISTS printer_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    printer_id INTEGER NOT NULL,
    printer_name TEXT NOT NULL,
    model TEXT NOT NULL,
    job_run_id INTEGER,
    observed_at TEXT NOT NULL,
    online INTEGER NOT NULL,
    state TEXT NOT NULL,
    job_name TEXT NOT NULL,
    progress_pct REAL NOT NULL DEFAULT 0,
    remaining_mins INTEGER NOT NULL DEFAULT 0,
    nozzle_temp REAL NOT NULL DEFAULT 0,
    nozzle_target REAL NOT NULL DEFAULT 0,
    bed_temp REAL NOT NULL DEFAULT 0,
    bed_target REAL NOT NULL DEFAULT 0,
    ams_slots_json TEXT NOT NULL DEFAULT '[]',
    FOREIGN KEY(job_run_id) REFERENCES print_runs(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_printer_samples_time
    ON printer_samples(observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_printer_samples_printer_time
    ON printer_samples(printer_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_printer_samples_state_time
    ON printer_samples(state, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_printer_samples_run_time
    ON printer_samples(job_run_id, observed_at);

CREATE TABLE IF NOT EXISTS printer_state (
    printer_id INTEGER PRIMARY KEY,
    printer_name TEXT NOT NULL,
    model TEXT NOT NULL,
    online INTEGER NOT NULL,
    state TEXT NOT NULL,
    job_name TEXT NOT NULL,
    progress_pct REAL NOT NULL DEFAULT 0,
    last_sample_at TEXT,
    active_run_id INTEGER,
    FOREIGN KEY(active_run_id) REFERENCES print_runs(id) ON DELETE SET NULL
);
"""


def _utc_now():
    return datetime.now(timezone.utc)


def _as_number(value, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _as_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return default


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def backup_database(source_path, target_path):
    """Create a transactionally consistent SQLite backup, including WAL data."""
    source = Path(source_path)
    target = Path(target_path)
    if not source.is_file():
        raise FileNotFoundError("Live history database does not exist")
    if source.resolve() == target.resolve():
        raise ValueError("Backup destination must differ from the live database")
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(source), timeout=10)) as source_db:
        with closing(sqlite3.connect(str(target), timeout=10)) as target_db:
            version = source_db.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION:
                raise sqlite3.DatabaseError("History database schema version is unsupported")
            source_db.backup(target_db)
            result = target_db.execute("PRAGMA integrity_check").fetchone()
            if not result or result[0] != "ok":
                raise sqlite3.DatabaseError("History backup integrity check failed")


def restore_database(backup_path, target_path):
    """Validate a backup first, then atomically replace the stopped live database."""
    target = Path(target_path)
    if Path(backup_path).resolve() == target.resolve():
        raise ValueError("Restore source must differ from the live database")
    temporary = target.with_name(target.name + ".restore.tmp")
    if temporary.exists():
        temporary.unlink()
    try:
        backup_database(backup_path, temporary)
    except (OSError, sqlite3.Error, ValueError):
        if temporary.exists():
            temporary.unlink()
        raise
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(target) + suffix)
        if sidecar.exists():
            sidecar.unlink()
    os.replace(temporary, target)


def job_name_pattern(query):
    """Build a partial-match LIKE pattern; `*` matches any text and `?` one character."""
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return "%" + escaped.replace("*", "%").replace("?", "_") + "%"


class HistoryStore:
    def __init__(
        self,
        db_path="/app/data/history.sqlite3",
        active_sample_seconds=60,
        idle_sample_seconds=300,
        sample_retention_days=90,
        event_retention_days=365,
        queue_size=8192,
    ):
        self.db_path = Path(db_path)
        self.active_sample_seconds = max(1, int(active_sample_seconds))
        self.idle_sample_seconds = max(1, int(idle_sample_seconds))
        self.sample_retention_days = max(1, int(sample_retention_days))
        self.event_retention_days = max(1, int(event_retention_days))
        self._queue = Queue(maxsize=max(1, int(queue_size)))
        self._ready = Event()
        self._thread = None
        self._state_lock = Lock()
        self._started = False
        self._last_error = None
        self._last_cleanup = None
        self._last_recorded_at = None
        self._written_updates = 0
        self._skipped_writes = 0
    def start(self):
        if self._started:
            return self.healthy
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self._set_error("History storage directory is unavailable")
            logger.error("History storage could not create its data directory (%s)", type(error).__name__)
            return False

        self._thread = Thread(
            target=self._run,
            name="history-writer",
            daemon=True,
        )
        self._thread.start()
        self._ready.wait(timeout=10)
        self._started = self._ready.is_set() and self._thread.is_alive()
        if not self._started:
            self._set_error("History writer did not start")
            logger.error("History writer did not become ready")
        return self.healthy

    @property
    def healthy(self):
        with self._state_lock:
            return bool(
                self._started
                and self._thread
                and self._thread.is_alive()
                and self._last_error is None
            )

    @property
    def last_error(self):
        with self._state_lock:
            return self._last_error

    def health(self):
        """Operator-facing status; error text is always one of this module's fixed messages."""
        with self._state_lock:
            last_recorded = self._last_recorded_at
            last_error = self._last_error
            written = self._written_updates
            skipped = self._skipped_writes
        last_cleanup = self._last_cleanup
        since_recorded = (
            max(0, int((_utc_now() - last_recorded).total_seconds())) if last_recorded else None
        )
        return {
            "available": self.healthy,
            "queued": self._queue.qsize(),
            "error": last_error,
            "last_recorded_at": last_recorded.isoformat(timespec="seconds") if last_recorded else None,
            "seconds_since_recorded": since_recorded,
            "last_cleanup_at": last_cleanup.isoformat(timespec="seconds") if last_cleanup else None,
            "sample_retention_days": self.sample_retention_days,
            "event_retention_days": self.event_retention_days,
            "updates_written": written,
            "updates_unchanged": skipped,
        }

    def submit(self, snapshot):
        if not self._started or not self._thread or not self._thread.is_alive():
            return False
        item = (dict(snapshot), _utc_now().isoformat(timespec="microseconds"))
        try:
            self._queue.put_nowait(item)
        except Full:
            self._set_error("History writer queue is full")
            logger.error("History writer queue is full; a telemetry update was not queued")
            return False
        return True

    def close(self, timeout=5):
        if not self._thread or not self._thread.is_alive():
            return
        try:
            self._queue.put(QUEUE_STOP, timeout=timeout)
        except Full:
            logger.error("History writer did not stop because its queue is full")
            return
        self._thread.join(timeout=timeout)

    def list_runs(
        self,
        printer_id=None,
        outcome=None,
        query=None,
        start_at=None,
        end_at=None,
        limit=50,
        offset=0,
    ):
        clauses = []
        params = []
        if printer_id is not None:
            clauses.append("printer_id = ?")
            params.append(printer_id)
        if outcome:
            clauses.append("outcome = ?")
            params.append(outcome)
        if query:
            clauses.append("job_name LIKE ? ESCAPE '\\'")
            params.append(job_name_pattern(query))
        if start_at:
            clauses.append("started_at >= ?")
            params.append(start_at)
        if end_at:
            clauses.append("started_at < ?")
            params.append(end_at)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with closing(self._read_connection()) as connection:
            total = connection.execute(
                "SELECT COUNT(*) FROM print_runs" + where, params
            ).fetchone()[0]
            rows = connection.execute(
                "SELECT id, printer_id, printer_name, model, job_name, started_at, "
                "ended_at, outcome, last_progress_pct FROM print_runs"
                + where
                + " ORDER BY started_at DESC, id DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
        return {"items": [dict(row) for row in rows], "total": total}

    def list_samples(self, run_id, limit=500):
        with closing(self._read_connection()) as connection:
            rows = connection.execute(
                "SELECT observed_at, online, state, job_name, progress_pct, "
                "remaining_mins, nozzle_temp, nozzle_target, bed_temp, bed_target, "
                "ams_slots_json FROM printer_samples WHERE job_run_id = ? "
                "ORDER BY observed_at ASC LIMIT ?",
                (run_id, limit),
            ).fetchall()
        samples = []
        for row in rows:
            sample = dict(row)
            sample["online"] = bool(sample["online"])
            sample["ams_slots"] = json.loads(sample.pop("ams_slots_json"))
            samples.append(sample)
        return samples

    def list_events(
        self,
        printer_id=None,
        event_type=None,
        state=None,
        query=None,
        start_at=None,
        end_at=None,
        limit=50,
        offset=0,
    ):
        clauses = []
        params = []
        if printer_id is not None:
            clauses.append("printer_id = ?")
            params.append(printer_id)
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        if state:
            clauses.append("state = ?")
            params.append(state)
        if query:
            clauses.append("job_name LIKE ? ESCAPE '\\'")
            params.append(job_name_pattern(query))
        if start_at:
            clauses.append("occurred_at >= ?")
            params.append(start_at)
        if end_at:
            clauses.append("occurred_at < ?")
            params.append(end_at)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with closing(self._read_connection()) as connection:
            total = connection.execute(
                "SELECT COUNT(*) FROM printer_events" + where, params
            ).fetchone()[0]
            rows = connection.execute(
                "SELECT id, printer_id, printer_name, model, job_run_id, occurred_at, "
                "event_type, state, job_name, progress_pct FROM printer_events"
                + where
                + " ORDER BY occurred_at DESC, id DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
        return {"items": [dict(row) for row in rows], "total": total}

    def _connect(self):
        connection = sqlite3.connect(str(self.db_path), timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def _read_connection(self):
        if not self.healthy:
            raise sqlite3.OperationalError("History storage is unavailable")
        return self._connect()

    def _run(self):
        connection = None
        try:
            connection = self._connect()
            connection.execute("PRAGMA auto_vacuum = INCREMENTAL")
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
            self._initialize_schema(connection)
            with self._state_lock:
                self._last_error = None
            self._ready.set()
            while True:
                try:
                    item = self._queue.get(timeout=1)
                except Empty:
                    continue
                try:
                    if item is QUEUE_STOP:
                        return
                    snapshot, observed_at = item
                    self._record(connection, snapshot, observed_at)
                    with self._state_lock:
                        self._last_error = None
                        self._last_recorded_at = _utc_now()
                except sqlite3.Error as error:
                    self._set_error("History database write failed")
                    logger.error("History database write failed (%s)", type(error).__name__)
                finally:
                    self._queue.task_done()
        except (OSError, sqlite3.Error, RuntimeError) as error:
            self._set_error("History database could not be initialized")
            logger.error("History database initialization failed (%s)", type(error).__name__)
            self._ready.set()
        finally:
            if connection is not None:
                connection.close()

    def _initialize_schema(self, connection):
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError("History database schema is newer than this application")
        if version == 0:
            with connection:
                connection.executescript(SCHEMA)
                connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._prune(connection, _utc_now())

    def _record(self, connection, raw, observed_at):
        printer_id = _as_int(raw.get("id"), -1)
        if printer_id < 1:
            return
        printer_name = str(raw.get("name") or "Printer")[:200]
        model = str(raw.get("model") or "")[:40]
        online = bool(raw.get("online"))
        state = raw.get("state")
        if state not in VALID_STATES:
            state = "offline" if not online else "idle"
        job_name = str(raw.get("job_name") or "")[:512]
        progress = min(100.0, max(0.0, _as_number(raw.get("progress_pct"))))
        remaining = max(0, _as_int(raw.get("remaining_mins")))
        nozzle_temp = _as_number(raw.get("nozzle_temp"))
        nozzle_target = _as_number(raw.get("nozzle_target"))
        bed_temp = _as_number(raw.get("bed_temp"))
        bed_target = _as_number(raw.get("bed_target"))
        ams_slots = raw.get("ams_slots")
        if not isinstance(ams_slots, list):
            ams_slots = []
        ams_json = json.dumps(ams_slots, separators=(",", ":"), ensure_ascii=True)
        active = state in ACTIVE_STATES

        with connection:
            previous = connection.execute(
                "SELECT * FROM printer_state WHERE printer_id = ?",
                (printer_id,),
            ).fetchone()
            previous_state = previous["state"] if previous else None
            previous_online = bool(previous["online"]) if previous else False
            previous_job = previous["job_name"] if previous else ""
            active_run_id = previous["active_run_id"] if previous else None
            previous_run_id = active_run_id
            last_sample_at = _timestamp(previous["last_sample_at"]) if previous else None
            events = []
            state_changed = previous_state != state
            online_changed = previous is None or previous_online != online

            if online_changed:
                events.append("online" if online else "offline")

            if active_run_id and active and previous_job and job_name and previous_job != job_name:
                self._finish_run(connection, active_run_id, observed_at, "replaced", progress)
                active_run_id = None

            if active and active_run_id is None:
                active_run_id = self._start_run(
                    connection, printer_id, printer_name, model, job_name, observed_at
                )
                events.append("print_started")
            elif active and previous_state != state:
                if state == "paused":
                    events.append("paused")
                elif previous_state == "paused" and state == "printing":
                    events.append("resumed")
                else:
                    events.append("state_changed")

            if active_run_id and previous_state in ACTIVE_STATES and not active:
                if state == "finished":
                    outcome, event_type = "completed", "print_completed"
                elif state == "error":
                    outcome, event_type = "failed", "print_failed"
                elif state == "idle":
                    outcome = "completed" if progress >= 100 else "stopped"
                    event_type = "print_completed" if outcome == "completed" else "print_stopped"
                else:
                    outcome, event_type = None, None
                if outcome:
                    self._finish_run(connection, active_run_id, observed_at, outcome, progress)
                    events.append(event_type)
                    active_run_id = None
            elif active_run_id and previous_state == "offline" and online and not active:
                self._finish_run(connection, active_run_id, observed_at, "interrupted", progress)
                events.append("print_interrupted")
                active_run_id = None
            elif state_changed and not events:
                events.append("state_changed")

            interval = (
                self.active_sample_seconds if active else self.idle_sample_seconds
            )
            sample_due = (
                previous is None
                or state_changed
                or online_changed
                or not last_sample_at
                or (_timestamp(observed_at) - last_sample_at).total_seconds() >= interval
            )

            # Printers report about once a second; most reports only move temperatures,
            # which are captured by the rate-limited samples. Skip the write entirely
            # when nothing durable changed, so the disk is not rewritten every second.
            if (
                not events
                and not sample_due
                and active_run_id == previous_run_id
                and previous["printer_name"] == printer_name
                and previous["model"] == model
                and previous["job_name"] == job_name
                and previous["progress_pct"] == progress
            ):
                with self._state_lock:
                    self._skipped_writes += 1
                return

            for event_type in dict.fromkeys(events):
                connection.execute(
                    "INSERT INTO printer_events "
                    "(printer_id, printer_name, model, job_run_id, occurred_at, "
                    "event_type, state, job_name, progress_pct) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        printer_id, printer_name, model,
                        active_run_id if active_run_id is not None else previous_run_id,
                        observed_at, event_type, state, job_name, progress,
                    ),
                )

            if active_run_id is not None:
                connection.execute(
                    "UPDATE print_runs SET last_progress_pct = ? WHERE id = ?",
                    (progress, active_run_id),
                )

            if sample_due:
                connection.execute(
                    "INSERT INTO printer_samples "
                    "(printer_id, printer_name, model, job_run_id, observed_at, online, "
                    "state, job_name, progress_pct, remaining_mins, nozzle_temp, "
                    "nozzle_target, bed_temp, bed_target, ams_slots_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        printer_id, printer_name, model,
                        active_run_id if active_run_id is not None else previous_run_id,
                        observed_at,
                        int(online), state, job_name, progress, remaining, nozzle_temp,
                        nozzle_target, bed_temp, bed_target, ams_json,
                    ),
                )
                last_sample_at = _timestamp(observed_at)

            connection.execute(
                "INSERT INTO printer_state "
                "(printer_id, printer_name, model, online, state, job_name, "
                "progress_pct, last_sample_at, active_run_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(printer_id) DO UPDATE SET "
                "printer_name=excluded.printer_name, model=excluded.model, "
                "online=excluded.online, state=excluded.state, "
                "job_name=excluded.job_name, progress_pct=excluded.progress_pct, "
                "last_sample_at=excluded.last_sample_at, active_run_id=excluded.active_run_id",
                (
                    printer_id, printer_name, model, int(online), state, job_name,
                    progress,
                    last_sample_at.isoformat(timespec="microseconds") if last_sample_at else None,
                    active_run_id,
                ),
            )
            with self._state_lock:
                self._written_updates += 1
        self._prune(connection, _timestamp(observed_at))

    @staticmethod
    def _start_run(connection, printer_id, name, model, job_name, started_at):
        cursor = connection.execute(
            "INSERT INTO print_runs "
            "(printer_id, printer_name, model, job_name, started_at, outcome) "
            "VALUES (?, ?, ?, ?, ?, 'in_progress')",
            (printer_id, name, model, job_name, started_at),
        )
        return cursor.lastrowid

    @staticmethod
    def _finish_run(connection, run_id, ended_at, outcome, progress):
        connection.execute(
            "UPDATE print_runs SET ended_at = ?, outcome = ?, last_progress_pct = ? "
            "WHERE id = ? AND ended_at IS NULL",
            (ended_at, outcome, progress, run_id),
        )

    def _prune(self, connection, now):
        now = now or _utc_now()
        if self._last_cleanup and (now - self._last_cleanup).total_seconds() < 3600:
            return
        sample_cutoff = (now - timedelta(days=self.sample_retention_days)).isoformat()
        event_cutoff = (now - timedelta(days=self.event_retention_days)).isoformat()
        with connection:
            connection.execute(
                "DELETE FROM printer_samples WHERE observed_at < ?",
                (sample_cutoff,),
            )
            connection.execute(
                "DELETE FROM printer_events WHERE occurred_at < ?",
                (event_cutoff,),
            )
            connection.execute(
                "DELETE FROM print_runs WHERE ended_at IS NOT NULL AND ended_at < ?",
                (event_cutoff,),
            )
        try:
            connection.execute("PRAGMA incremental_vacuum(200)")
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            connection.execute("PRAGMA optimize")
        except sqlite3.Error:
            pass
        self._last_cleanup = now

    def _set_error(self, message):
        with self._state_lock:
            self._last_error = message


def _run_cli():
    parser = argparse.ArgumentParser(description="Maintain Bambu dashboard history data")
    subparsers = parser.add_subparsers(dest="command", required=True)
    backup_parser = subparsers.add_parser("backup", help="Create a consistent SQLite backup")
    backup_parser.add_argument("destination")
    restore_parser = subparsers.add_parser(
        "restore", help="Validate a backup and replace the stopped live database"
    )
    restore_parser.add_argument("source")
    args = parser.parse_args()
    database = os.environ.get("HISTORY_DB_PATH", "/app/data/history.sqlite3")
    try:
        if args.command == "backup":
            backup_database(database, args.destination)
        else:
            restore_database(args.source, database)
    except (OSError, sqlite3.Error, ValueError) as error:
        logger.error("History %s failed (%s)", args.command, type(error).__name__)
        raise SystemExit(1) from error
    print(f"History {args.command} completed and passed its integrity check.")


if __name__ == "__main__":
    _run_cli()
