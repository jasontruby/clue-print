"""Read-only Google Sheet sync for Active/Down printer status."""
import os
import re
import threading
import time
from datetime import datetime, timezone


DOWN_VALUES = frozenset({"down", "inactive", "retired", "offline", "maintenance"})


class SheetStatusStore:
    """Thread-safe, never-clear replacement for the latest sheet snapshot."""

    def __init__(self):
        self._lock = threading.RLock()
        self._status = {}
        self._last_synced_at = None
        self._last_error = None

    def replace(self, fresh):
        with self._lock:
            for key in list(self._status):
                if key not in fresh:
                    del self._status[key]
            self._status.update(fresh)
            self._last_synced_at = datetime.now(timezone.utc)
            self._last_error = None

    def snapshot(self):
        with self._lock:
            return dict(self._status)

    def health(self):
        with self._lock:
            return {
                "synced": self._last_synced_at.isoformat() if self._last_synced_at else None,
                "error": self._last_error,
            }

    def fail(self, error):
        with self._lock:
            self._last_error = str(error)


def _normalized(value):
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _header_map(row):
    result = {}
    for index, value in enumerate(row):
        normalized = _normalized(value)
        if normalized in ("id", "printerid", "printer"):
            result["printer"] = index
        elif normalized in ("status", "state", "downstatus", "availability"):
            result["status"] = index
        elif normalized in ("name", "printername"):
            result.setdefault("name", index)
        elif normalized in ("model", "modelname"):
            result.setdefault("model", index)
    return result


def parse_sheet_status(values):
    if not values:
        return {}
    headers = _header_map(values[0])
    status_index = headers.get("status")
    if status_index is None:
        return {}
    printer_index = headers.get("printer")
    name_index = headers.get("name")
    model_index = headers.get("model")
    result = {}
    for row in values[1:]:
        if not row:
            continue
        raw_status = row[status_index].strip().lower() if status_index < len(row) else ""
        is_down = raw_status in DOWN_VALUES
        key_candidates = []
        if printer_index is not None and printer_index < len(row):
            key_candidates.append(str(row[printer_index]).strip())
        if name_index is not None and name_index < len(row):
            key_candidates.append(str(row[name_index]).strip())
        for key in key_candidates:
            if key:
                result[_normalized(key)] = {
                    "is_down": is_down,
                    "status": raw_status,
                    "model": row[model_index].strip() if model_index is not None and model_index < len(row) else None,
                }
    return result


def fetch_sheet_values(sheet_id, range_name):
    credentials_file = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if not credentials_file:
        raise RuntimeError("GOOGLE_APPLICATION_CREDENTIALS is not configured")
    if not sheet_id:
        raise RuntimeError("ACTIVE_DOWN_SHEET_ID is not configured")

    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    credentials = service_account.Credentials.from_service_account_file(
        credentials_file,
        scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"],
    )
    service = build("sheets", "v4", credentials=credentials, cache_discovery=False)
    response = service.spreadsheets().values().get(
        spreadsheetId=sheet_id,
        range=range_name,
    ).execute()
    return response.get("values", [])


class GoogleSheetStatusSyncer:
    def __init__(self, store, poll_interval=300):
        self.store = store
        self.poll_interval = max(30, int(poll_interval))
        self.sheet_id = os.environ.get("ACTIVE_DOWN_SHEET_ID", "")
        self.range_name = os.environ.get("ACTIVE_DOWN_SHEET_RANGE", "Active Down!A:Z")

    def sync_once(self):
        try:
            values = fetch_sheet_values(self.sheet_id, self.range_name)
            fresh = parse_sheet_status(values)
            self.store.replace(fresh)
            return True
        except Exception as error:
            fixed = type(error).__name__
            self.store.fail(fixed)
            return False

    def run(self, stop_event):
        while not stop_event.wait(self.poll_interval):
            self.sync_once()


def start_background_sync(store):
    stop_event = threading.Event()
    syncer = GoogleSheetStatusSyncer(store)
    syncer.sync_once()
    thread = threading.Thread(
        target=syncer.run,
        args=(stop_event,),
        name="sheet-status-sync",
        daemon=True,
    )
    thread.start()
    return syncer, thread, stop_event
