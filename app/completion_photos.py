"""Bounded, one-time completion JPEGs in the existing persistent history database."""
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

from app.bambu_camera import CameraError
from app.snapshot_worker import Snapshot


class CompletionPhotoStore:
    def __init__(self, db_path):
        self.db_path = str(db_path)

    def _connect(self):
        connection = sqlite3.connect(self.db_path, timeout=0.5)
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def initialize(self):
        with closing(self._connect()) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS print_completion_snapshots (
                    run_id INTEGER PRIMARY KEY REFERENCES print_runs(id) ON DELETE CASCADE,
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
            with closing(self._connect()) as connection:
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
            with closing(self._connect()) as connection:
                row = connection.execute("""
                    SELECT jpeg, captured_at, etag FROM print_completion_snapshots
                    WHERE printer_id = ? AND run_id = ?
                """, (printer_id, run_id)).fetchone()
            return Snapshot(row[0], datetime.fromisoformat(row[1]), row[2]) if row else None
        except sqlite3.Error:
            raise CameraError("completion_storage_failed") from None

    def save(self, printer_id, run_id, image):
        try:
            with closing(self._connect()) as connection, connection:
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
            with closing(self._connect()) as connection, connection:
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
