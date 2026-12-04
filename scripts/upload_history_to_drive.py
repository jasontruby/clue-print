#!/usr/bin/env python3
"""Manually upload a filtered, sanitized history CSV to a Google Drive folder."""

import argparse
import csv
import hashlib
import io
import json
import math
import os
from contextlib import contextmanager
from pathlib import Path
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

if os.name == "nt":
    import msvcrt
else:
    import fcntl


MAX_EXPORT_ROWS = 10000
MAX_EXPORT_BYTES = 20 * 1024 * 1024
DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.file"]
RUN_HEADERS = [
    "Started (UTC)", "Ended (UTC)", "Printer", "Printer ID",
    "Model", "Job name", "Outcome", "Progress (%)",
]
EVENT_HEADERS = [
    "Occurred (UTC)", "Printer", "Printer ID", "Model",
    "Event", "State", "Job name", "Progress (%)",
]


def build_export_url(base_url, kind, filters):
    if kind not in {"runs", "events"}:
        raise ValueError("kind must be runs or events")
    parsed = urlsplit(base_url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("api-url must be an HTTP(S) base URL without credentials or query")

    query = _normalized_filters(kind, filters)
    query["kind"] = kind
    endpoint = base_url.rstrip("/") + "/api/status/history/export.csv"
    return endpoint + "?" + urlencode(query)


def _normalized_filters(kind, filters):
    allowed = {"printer_id", "from", "to", "q"}
    if kind == "runs":
        allowed.add("outcome")
    elif kind == "events":
        allowed.update({"state", "type"})
    else:
        raise ValueError("kind must be runs or events")
    return {
        key: str(value).strip() if key == "q" else str(value)
        for key, value in filters.items()
        if key in allowed and value is not None and value != ""
    }


def export_identity(api_url, kind, filters):
    build_export_url(api_url, kind, filters)
    identity = {
        "source": api_url.rstrip("/"),
        "kind": kind,
        "filters": _normalized_filters(kind, filters),
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@contextmanager
def exclusive_upload_lock():
    lock_path = Path(tempfile.gettempdir()) / "clue-print-drive-history-upload.lock"
    with lock_path.open("a+b") as lock_file:
        lock_file.seek(0, os.SEEK_END)
        if lock_file.tell() == 0:
            lock_file.write(b"\0")
            lock_file.flush()
        lock_file.seek(0)
        try:
            if os.name == "nt":
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("another history upload is already running") from None
        try:
            yield
        finally:
            lock_file.seek(0)
            if os.name == "nt":
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def validate_csv_export(payload, kind):
    if kind not in {"runs", "events"}:
        raise ValueError("kind must be runs or events")
    if not isinstance(payload, bytes) or len(payload) > MAX_EXPORT_BYTES:
        raise ValueError("history export is too large or invalid")
    if not payload.startswith(b"\xef\xbb\xbf"):
        raise ValueError("history export is not the expected UTF-8 spreadsheet CSV")
    try:
        text = payload.decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text, newline="")))
    except (UnicodeDecodeError, csv.Error):
        raise ValueError("history export is not valid UTF-8 CSV") from None

    expected_headers = RUN_HEADERS if kind == "runs" else EVENT_HEADERS
    if not rows or rows[0] != expected_headers:
        raise ValueError("history export has an unexpected column layout")
    if len(rows) - 1 > MAX_EXPORT_ROWS:
        raise ValueError("history export exceeds the 10,000 row limit")
    if any(len(row) != len(expected_headers) for row in rows[1:]):
        raise ValueError("history export contains a malformed row")

    if kind == "runs":
        text_columns = {0, 1, 2, 4, 5, 6}
        numeric_columns = {3, 7}
    else:
        text_columns = {0, 1, 3, 4, 5, 6}
        numeric_columns = {2, 7}
    for row in rows[1:]:
        for index in text_columns:
            cell = row[index]
            if any(ord(character) < 32 or ord(character) == 127 for character in cell):
                raise ValueError("history export contains unclean text")
            if cell.lstrip().startswith(("=", "+", "-", "@")):
                raise ValueError("history export contains an unsafe spreadsheet cell")
        for index in numeric_columns:
            if row[index]:
                try:
                    number = float(row[index])
                except ValueError:
                    raise ValueError("history export contains a non-numeric value") from None
                if not math.isfinite(number):
                    raise ValueError("history export contains a non-finite number")
    return len(rows) - 1


def fetch_history_csv(api_url, kind, filters):
    url = build_export_url(api_url, kind, filters)
    request = Request(url, headers={"Accept": "text/csv"})
    try:
        with urlopen(request, timeout=30) as response:
            if response.headers.get_content_type() != "text/csv":
                raise RuntimeError("history API did not return a CSV file")
            payload = response.read(MAX_EXPORT_BYTES + 1)
    except HTTPError as error:
        raise RuntimeError(
            f"history export was rejected with HTTP {error.code}"
        ) from None
    except URLError:
        raise RuntimeError("history API is unreachable") from None
    validate_csv_export(payload, kind)
    return payload


def _execute_drive_request(request, http_error_types):
    try:
        return request.execute()
    except http_error_types as error:
        status = getattr(getattr(error, "resp", None), "status", "unknown")
        raise RuntimeError(
            f"Google Drive rejected the request (HTTP {status})"
        ) from None
    except (TimeoutError, ConnectionError, OSError):
        raise RuntimeError("Google Drive could not be reached") from None


def upload_csv_to_drive(
    service,
    media_upload,
    folder_id,
    kind,
    payload,
    api_url,
    filters,
    http_error_types=(),
):
    if not folder_id or not folder_id.strip():
        raise ValueError("a Google Drive folder ID is required")
    folder_id = folder_id.strip()
    row_count = validate_csv_export(payload, kind)
    export_key = export_identity(api_url, kind, filters)
    payload_hash = hashlib.sha256(payload).hexdigest()
    filename = f"printer-history-{kind}-{export_key[:16]}.csv"
    query_folder = folder_id.replace("\\", "\\\\").replace("'", "\\'")
    query_key = export_key.replace("\\", "\\\\").replace("'", "\\'")
    folder = _execute_drive_request(
        service.files().get(
            fileId=folder_id,
            fields="id,mimeType,driveId,trashed",
            supportsAllDrives=True,
        ),
        http_error_types,
    )
    if (
        folder.get("mimeType") != "application/vnd.google-apps.folder"
        or not folder.get("driveId")
        or folder.get("trashed")
    ):
        raise ValueError("target must be an active folder in a Google Shared Drive")
    query = (
        f"'{query_folder}' in parents and "
        "appProperties has { key='historyExportKey' "
        f"and value='{query_key}' }} and trashed = false"
    )
    search_result = _execute_drive_request(service.files().list(
        q=query,
        pageSize=2,
        fields="files(id,name,appProperties)",
        supportsAllDrives=True,
        includeItemsFromAllDrives=True,
        corpora="drive",
        driveId=folder["driveId"],
    ), http_error_types)
    if search_result.get("incompleteSearch"):
        raise RuntimeError(
            "Drive could not confirm whether this export already exists; "
            "upload skipped to prevent duplicates"
        )
    existing = search_result.get("files", [])
    if len(existing) > 1:
        raise RuntimeError(
            "Drive already contains duplicate files for this export; "
            "no additional file was created"
        )
    app_properties = {
        "historyExportKey": export_key,
        "historyExportSha256": payload_hash,
    }
    if existing:
        drive_file = existing[0]
        if drive_file.get("appProperties", {}).get("historyExportSha256") == payload_hash:
            return drive_file.get("name", filename), row_count, "Already up to date"
        media_body = media_upload(
            io.BytesIO(payload), mimetype="text/csv", resumable=True
        )
        result = _execute_drive_request(service.files().update(
            fileId=drive_file["id"],
            body={"name": filename, "appProperties": app_properties},
            media_body=media_body,
            fields="id,name",
            supportsAllDrives=True,
        ), http_error_types)
        action = "Updated"
    else:
        media_body = media_upload(io.BytesIO(payload), mimetype="text/csv", resumable=True)
        result = _execute_drive_request(service.files().create(
            body={
                "name": filename,
                "mimeType": "text/csv",
                "parents": [folder_id],
                "appProperties": app_properties,
            },
            media_body=media_body,
            fields="id,name",
            supportsAllDrives=True,
        ), http_error_types)
        action = "Created"
    if not isinstance(result, dict) or not result.get("id") or not result.get("name"):
        raise RuntimeError("Google Drive returned incomplete upload details")
    return result["name"], row_count, action


def create_drive_service(credentials_file):
    if not credentials_file or not os.path.isfile(credentials_file):
        raise RuntimeError(
            "Google service-account credentials file is missing; "
            "set GOOGLE_APPLICATION_CREDENTIALS"
        )
    try:
        from google.auth.exceptions import GoogleAuthError
        from google.oauth2.service_account import Credentials
        from googleapiclient.discovery import build
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaIoBaseUpload
    except ImportError:
        raise RuntimeError(
            "Drive upload support is not installed; run "
            "python -m pip install -r scripts/requirements-drive.txt"
        ) from None

    try:
        credentials = Credentials.from_service_account_file(
            credentials_file,
            scopes=DRIVE_SCOPES,
        )
    except (OSError, ValueError, GoogleAuthError):
        raise RuntimeError(
            "Google service-account credentials could not be loaded"
        ) from None
    service = build("drive", "v3", credentials=credentials, cache_discovery=False)
    return (
        service,
        MediaIoBaseUpload,
        HttpError,
    )


def _arguments():
    parser = argparse.ArgumentParser(
        description="Push a filtered printer-history CSV to a preconfigured Google Drive folder"
    )
    parser.add_argument("--kind", choices=("runs", "events"), required=True)
    parser.add_argument("--folder-id", default=os.environ.get("GOOGLE_DRIVE_FOLDER_ID"))
    parser.add_argument(
        "--credentials",
        default=os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"),
        help="Service-account JSON path; defaults to GOOGLE_APPLICATION_CREDENTIALS",
    )
    parser.add_argument("--api-url", default="http://127.0.0.1:8080")
    parser.add_argument("--printer-id")
    parser.add_argument(
        "--outcome",
        choices=("in_progress", "completed", "failed", "stopped", "interrupted", "replaced"),
    )
    parser.add_argument(
        "--state",
        choices=("printing", "paused", "finished", "error", "idle", "offline"),
    )
    parser.add_argument(
        "--type",
        choices=(
            "online", "offline", "print_started", "paused", "resumed",
            "print_completed", "print_failed", "print_stopped",
            "print_interrupted", "state_changed",
        ),
    )
    parser.add_argument("--from", dest="date_from")
    parser.add_argument("--to", dest="date_to")
    parser.add_argument("--q", help="Filter by text in the job name (maximum 120 characters)")
    args = parser.parse_args()
    if not args.folder_id:
        parser.error("--folder-id or GOOGLE_DRIVE_FOLDER_ID is required")
    if not args.credentials:
        parser.error("--credentials or GOOGLE_APPLICATION_CREDENTIALS is required")
    if args.kind == "runs" and (args.state or args.type):
        parser.error("--state and --type apply only to event exports")
    if args.kind == "events" and args.outcome:
        parser.error("--outcome applies only to run exports")
    if args.printer_id is not None:
        try:
            if int(args.printer_id) < 1:
                raise ValueError
        except ValueError:
            parser.error("--printer-id must be a positive integer")
    if args.q is not None and len(args.q) > 120:
        parser.error("--q must be 120 characters or fewer")
    return parser, args


def main():
    parser, args = _arguments()
    filters = {
        "printer_id": args.printer_id,
        "outcome": args.outcome,
        "state": args.state,
        "type": args.type,
        "from": args.date_from,
        "to": args.date_to,
        "q": args.q,
    }
    try:
        with exclusive_upload_lock():
            payload = fetch_history_csv(args.api_url, args.kind, filters)
            service, media_upload, http_error = create_drive_service(args.credentials)
            filename, row_count, action = upload_csv_to_drive(
                service,
                media_upload,
                args.folder_id,
                args.kind,
                payload,
                args.api_url,
                filters,
                http_error_types=(http_error,),
            )
    except (RuntimeError, OSError, ValueError) as error:
        parser.exit(1, f"Upload failed: {error}\n")
    print(f"{action} {row_count} {args.kind} rows in Google Drive as {filename}.")


if __name__ == "__main__":
    main()
