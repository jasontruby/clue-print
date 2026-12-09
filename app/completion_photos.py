"""Bounded, one-time completion JPEGs backed by SQLite on the persistent data volume.

Reads recorded print-run identity from history.sqlite3 and stores JPEG BLOBs in
either a dedicated completion_photos.sqlite3 file (production default, keeping
history.sqlite3 backups compact and lock-free) or the same DB when a single path
is supplied.
"""
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.bambu_camera import CameraError
from app.snapshot_worker import Snapshot


class CompletionPhotoStore:
    def __init__(self, db_path, photo_db_path=None):
        self.history_db_path = str(db_path)
        self.db_path = str(photo_db_path or db_path)
        self._same_db = Path(self.history_db_path) == Path(self.db_path)

    def _connect_photos(self):
        connection = sqlite3.connect(self.db_path, timeout=5.0)
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _connect_history_ro(self):
        if self._same_db:
            return self._connect_photos()
        connection = sqlite3.connect(
            f"file:{self.history_db_path}?mode=ro", uri=True, timeout=5.0
        )
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def initialize(self):
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        fk_clause = " REFERENCES print_runs(id) ON DELETE CASCADE" if self._same_db else ""
        with closing(self._connect_photos()) as connection, connection:
            connection.execute("PRAGMA auto_vacuum = INCREMENTAL")
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
            connection.execute(f"""
                CREATE TABLE IF NOT EXISTS print_completion_snapshots (
                    run_id INTEGER PRIMARY KEY{fk_clause},
                    printer_id INTEGER NOT NULL,
                    captured_at TEXT NOT NULL,
                    etag TEXT NOT NULL,
                    jpeg BLOB NOT NULL
                )
            """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS completion_photo_printer
                ON print_completion_snapshots(printer_id, captured_at DESC)
            """)
        self.prune()

    def run_id(self, printer_id, job_name):
        try:
            with closing(self._connect_history_ro()) as connection:
                row = connection.execute("""
                    SELECT r.id, r.job_name, r.outcome, s.state, s.job_name
                    FROM print_runs r JOIN printer_state s ON s.printer_id = r.printer_id
                    WHERE r.printer_id = ? ORDER BY r.id DESC LIMIT 1
                """, (printer_id,)).fetchone()
            if row and row[1] == job_name and row[2] == "completed" and (
                row[3] == "finished" and row[4] == job_name
            ):
                return row[0]
            return None
        except sqlite3.Error:
            raise CameraError("completion_storage_failed") from None

    def get(self, printer_id, run_id):
        try:
            with closing(self._connect_photos()) as connection:
                row = connection.execute("""
                    SELECT jpeg, captured_at, etag FROM print_completion_snapshots
                    WHERE printer_id = ? AND run_id = ?
                """, (printer_id, run_id)).fetchone()
            return Snapshot(row[0], datetime.fromisoformat(row[1]), row[2]) if row else None
        except sqlite3.Error:
            raise CameraError("completion_storage_failed") from None

    def save(self, printer_id, run_id, image):
        try:
            with closing(self._connect_photos()) as connection, connection:
                connection.execute("""
                    INSERT OR IGNORE INTO print_completion_snapshots
                    (run_id, printer_id, captured_at, etag, jpeg) VALUES (?, ?, ?, ?, ?)
                """, (run_id, printer_id, image.captured_at.isoformat(), image.etag, image.jpeg))
            self.prune()
        except sqlite3.Error:
            raise CameraError("completion_storage_failed") from None

    def prune(self):
        cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        try:
            with closing(self._connect_photos()) as connection, connection:
                connection.execute(
                    "DELETE FROM print_completion_snapshots WHERE captured_at < ?", (cutoff,)
                )
                connection.execute("""
                    DELETE FROM print_completion_snapshots WHERE run_id IN (
                        SELECT run_id FROM (
                            SELECT run_id, ROW_NUMBER() OVER (
                                PARTITION BY printer_id ORDER BY captured_at DESC, run_id DESC
                            ) AS position FROM print_completion_snapshots
                        ) WHERE position > 50
                    )
                """)
                connection.execute("PRAGMA incremental_vacuum(500)")
        except sqlite3.Error:
            raise CameraError("completion_storage_failed") from None
