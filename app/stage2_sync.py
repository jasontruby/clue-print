"""Read-only Stage 2 ingestion for the Drive print catalog and Asana plate tasks."""
import base64
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlencode

from app.plate_matcher import normalize_plate_name

logger = logging.getLogger("api.stage2")

SHEETS_READONLY_SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
_SHA256_DIGESTINFO_PREFIX = bytes.fromhex(
    "3031300d060960864801650304020105000420"
)
_TOKEN_LOCK = threading.RLock()
_TOKEN_CACHE = {}


CATALOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS print_db_catalog (
    canonical_key TEXT PRIMARY KEY,
    game TEXT NOT NULL DEFAULT '',
    unit TEXT NOT NULL DEFAULT '',
    plate_name TEXT NOT NULL DEFAULT '',
    est_hours REAL NOT NULL DEFAULT 1.0,
    raw_name TEXT NOT NULL DEFAULT '',
    synced_at TEXT NOT NULL
);
"""

ASANA_SCHEMA = """
CREATE TABLE IF NOT EXISTS asana_plate_tasks (
    gid TEXT PRIMARY KEY,
    canonical_key TEXT,
    name TEXT NOT NULL,
    completed INTEGER NOT NULL DEFAULT 0,
    due_on TEXT,
    gate_due_on TEXT,
    est_hours REAL,
    assigned_printer TEXT,
    permalink_url TEXT,
    synced_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asana_plate_tasks_key
    ON asana_plate_tasks(canonical_key);
CREATE TABLE IF NOT EXISTS print_db_unmatched (
    raw_name TEXT PRIMARY KEY,
    synced_at TEXT NOT NULL
);
"""


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Stage2Store:
    def __init__(self, db_path):
        self.db_path = db_path
        self._health_lock = threading.RLock()
        self._sync_health = {
            "drive": {"last_synced_at": None, "last_error": None, "count": 0},
            "asana": {"last_synced_at": None, "last_error": None, "count": 0},
        }

    def record_sync_result(self, source, count=0, error=None):
        with self._health_lock:
            bucket = self._sync_health.setdefault(
                source, {"last_synced_at": None, "last_error": None, "count": 0}
            )
            if error is None:
                bucket["last_synced_at"] = utc_now()
                bucket["last_error"] = None
                bucket["count"] = int(count)
            else:
                bucket["last_error"] = str(error)

    def sync_health(self):
        with self._health_lock:
            return {
                "drive": {
                    "configured": bool(os.environ.get("DRIVE_PRINT_DB_SHEET_ID")),
                    **dict(self._sync_health["drive"]),
                },
                "asana": {
                    "configured": bool(
                        os.environ.get("ASANA_PROJECT_GID")
                        and os.environ.get("ASANA_READ_PAT")
                    ),
                    **dict(self._sync_health["asana"]),
                },
            }

    def initialize(self):
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.db_path, timeout=10)
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA busy_timeout = 10000")
            connection.execute("PRAGMA auto_vacuum = INCREMENTAL")
            connection.executescript(CATALOG_SCHEMA)
            connection.executescript(ASANA_SCHEMA)
            columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(asana_plate_tasks)")
            }
            if "assigned_printer" not in columns:
                connection.execute(
                    "ALTER TABLE asana_plate_tasks ADD COLUMN assigned_printer TEXT"
                )
            connection.commit()
        finally:
            connection.close()

    def replace_print_catalog(self, records, unmatched=()):
        connection = sqlite3.connect(self.db_path, timeout=10)
        try:
            connection.execute("PRAGMA busy_timeout = 10000")
            connection.execute("BEGIN")
            connection.execute("DELETE FROM print_db_catalog")
            connection.execute("DELETE FROM print_db_unmatched")
            for record in records:
                connection.execute(
                    "INSERT INTO print_db_catalog "
                    "(canonical_key, game, unit, plate_name, est_hours, raw_name, synced_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        record["canonical_key"],
                        record.get("game", ""),
                        record.get("unit", ""),
                        record.get("plate_name", ""),
                        record.get("est_hours", 1.0),
                        record.get("raw_name", ""),
                        utc_now(),
                    ),
                )
            for raw_name in unmatched:
                connection.execute(
                    "INSERT OR REPLACE INTO print_db_unmatched (raw_name, synced_at) "
                    "VALUES (?, ?)",
                    (raw_name, utc_now()),
                )
            connection.commit()
        finally:
            connection.close()

    def replace_asana_tasks(self, records):
        connection = sqlite3.connect(self.db_path, timeout=10)
        try:
            connection.execute("PRAGMA busy_timeout = 10000")
            connection.execute("BEGIN")
            connection.execute("DELETE FROM asana_plate_tasks")
            for record in records:
                connection.execute(
                    "INSERT INTO asana_plate_tasks "
                    "(gid, canonical_key, name, completed, due_on, gate_due_on, "
                    "est_hours, assigned_printer, permalink_url, synced_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        record["gid"],
                        record.get("canonical_key"),
                        record["name"],
                        1 if record.get("completed") else 0,
                        record.get("due_on"),
                        record.get("gate_due_on"),
                        record.get("est_hours"),
                        record.get("assigned_printer"),
                        record.get("permalink_url"),
                        utc_now(),
                    ),
                )
            connection.commit()
        finally:
            connection.close()


def _b64url(raw_bytes):
    return base64.urlsafe_b64encode(raw_bytes).rstrip(b"=").decode("ascii")


def _read_der_tlv(data, offset):
    if offset + 2 > len(data):
        raise ValueError("Truncated DER structure")
    tag = data[offset]
    length = data[offset + 1]
    pos = offset + 2
    if length & 0x80:
        num_len = length & 0x7F
        if num_len == 0 or pos + num_len > len(data):
            raise ValueError("Invalid DER length encoding")
        length = int.from_bytes(data[pos:pos + num_len], "big")
        pos += num_len
    end = pos + length
    if end > len(data):
        raise ValueError("DER element exceeds input length")
    return tag, data[pos:end], end


def _read_der_sequence(data):
    tag, inner, next_offset = _read_der_tlv(data, 0)
    if tag != 0x30 or next_offset != len(data):
        raise ValueError("Expected DER SEQUENCE")
    items = []
    offset = 0
    while offset < len(inner):
        item_tag, item_val, offset = _read_der_tlv(inner, offset)
        items.append((item_tag, item_val))
    return items


def _decode_pem_block(pem_text, label):
    header = f"-----BEGIN {label}-----"
    footer = f"-----END {label}-----"
    if header not in pem_text or footer not in pem_text:
        return None
    body = pem_text.split(header, 1)[1].split(footer, 1)[0]
    return base64.b64decode("".join(body.split()))


def _parse_rsa_private_key(pem_text):
    """Parse a PKCS#8 or PKCS#1 RSA private key PEM into (n, e, d)."""
    pkcs8_der = _decode_pem_block(pem_text, "PRIVATE KEY")
    if pkcs8_der is not None:
        outer = _read_der_sequence(pkcs8_der)
        if len(outer) < 3 or outer[2][0] != 0x04:
            raise ValueError("Invalid PKCS#8 RSA private key")
        pkcs1_der = outer[2][1]
    else:
        pkcs1_der = _decode_pem_block(pem_text, "RSA PRIVATE KEY")
        if pkcs1_der is None:
            raise ValueError("Unsupported private key PEM format")
    fields = _read_der_sequence(pkcs1_der)
    if len(fields) < 4 or any(fields[idx][0] != 0x02 for idx in range(4)):
        raise ValueError("Invalid PKCS#1 RSA private key")
    n = int.from_bytes(fields[1][1], "big")
    e = int.from_bytes(fields[2][1], "big")
    d = int.from_bytes(fields[3][1], "big")
    if n <= 0 or e <= 1 or d <= 0:
        raise ValueError("Invalid RSA key parameters")
    return n, e, d


def _sign_rs256(message, pem_key):
    """Sign bytes using RFC 8017 EMSA-PKCS1-v1_5 SHA-256 with pure stdlib math."""
    n, e, d = _parse_rsa_private_key(pem_key)
    k = (n.bit_length() + 7) // 8
    digest_info = _SHA256_DIGESTINFO_PREFIX + hashlib.sha256(message).digest()
    ps_len = k - len(digest_info) - 3
    if ps_len < 8:
        raise ValueError("RSA key modulus too short for RS256")
    em = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + digest_info
    em_int = int.from_bytes(em, "big")
    sig_int = pow(em_int, d, n)
    if pow(sig_int, e, n) != em_int:
        raise ValueError("RSA signature verification failed")
    return sig_int.to_bytes(k, "big")


def _fetch_service_account_token(credentials_file, scope=SHEETS_READONLY_SCOPE):
    """Exchange a signed service-account JWT for an OAuth2 bearer token (cached)."""
    cache_key = (str(credentials_file), scope)
    now = int(time.time())
    with _TOKEN_LOCK:
        cached = _TOKEN_CACHE.get(cache_key)
        if cached and cached[1] - 60 > now:
            return cached[0]

    try:
        creds = json.loads(Path(credentials_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RuntimeError("Google service-account credentials could not be loaded") from None
    client_email = creds.get("client_email", "")
    private_key = creds.get("private_key", "")
    token_uri = creds.get("token_uri", "https://oauth2.googleapis.com/token")
    if not client_email or not private_key or not str(token_uri).startswith("https://"):
        raise RuntimeError("Google service-account credentials are incomplete")

    header_b64 = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    claims_b64 = _b64url(json.dumps({
        "iss": client_email,
        "scope": scope,
        "aud": token_uri,
        "iat": now,
        "exp": now + 3600,
    }, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{claims_b64}".encode("ascii")
    try:
        signature = _sign_rs256(signing_input, private_key)
    except ValueError:
        raise RuntimeError("Google service-account key could not sign token request") from None

    assertion = f"{header_b64}.{claims_b64}.{_b64url(signature)}"
    body = urlencode({
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": assertion,
    }).encode("utf-8")
    token_request = urllib.request.Request(
        token_uri,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(token_request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    access_token = payload.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise RuntimeError("Google OAuth2 response did not include an access token")
    try:
        expires_in = int(payload.get("expires_in", 3600))
    except (TypeError, ValueError):
        expires_in = 3600
    with _TOKEN_LOCK:
        _TOKEN_CACHE[cache_key] = (access_token, now + max(60, expires_in))
    return access_token


def fetch_sheet_values(sheet_id, range_name):
    credentials_file = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if not credentials_file:
        raise RuntimeError("GOOGLE_APPLICATION_CREDENTIALS is not configured")
    if not sheet_id:
        raise RuntimeError("DRIVE_PRINT_DB_SHEET_ID is not configured")
    token = _fetch_service_account_token(credentials_file, SHEETS_READONLY_SCOPE)
    url = (
        f"https://sheets.googleapis.com/v4/spreadsheets/"
        f"{quote(sheet_id, safe='')}/values/{quote(range_name, safe='')}"
    )
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return payload.get("values", [])


def _float_hours(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class DrivePrintDbSyncer:
    def __init__(self, store):
        self.store = store
        self.sheet_id = os.environ.get("DRIVE_PRINT_DB_SHEET_ID", "")
        self.range_name = os.environ.get("DRIVE_PRINT_DB_RANGE", "Print DB!A:Z")

    def sync_once(self):
        values = fetch_sheet_values(self.sheet_id, self.range_name)
        if not values:
            return 0
        headers = {str(value).strip().lower(): index for index, value in enumerate(values[0])}
        plate_index = next(
            (headers[key] for key in ("plate", "plate name", "canonical name", "name")
             if key in headers),
            None,
        )
        if plate_index is None:
            raise RuntimeError("Drive print DB has no plate-name column")
        est_index = next(
            (headers[key] for key in ("est hours", "estimated hours", "hours")
             if key in headers),
            None,
        )
        records = []
        unmatched = []
        for row in values[1:]:
            if plate_index >= len(row):
                continue
            raw_name = str(row[plate_index]).strip()
            identity = normalize_plate_name(raw_name)
            if not identity:
                if raw_name:
                    unmatched.append(raw_name)
                continue
            canonical_key = identity.canonical_key
            records.append({
                "canonical_key": canonical_key,
                "game": identity.game_code,
                "unit": identity.unit_code,
                "plate_name": identity.plate_slug,
                "est_hours": _float_hours(row[est_index]) if est_index is not None and est_index < len(row) else 1.0,
                "raw_name": raw_name,
            })
        self.store.replace_print_catalog(records, unmatched)
        return len(records)


def fetch_asana_tasks(project_gid, read_pat):
    if not read_pat:
        raise RuntimeError("ASANA_READ_PAT is not configured")
    if not project_gid:
        raise RuntimeError("ASANA_PROJECT_GID is not configured")
    tasks = []
    offset = None
    while True:
        params = {
            "project": project_gid,
            "completed_since": "now",
            "limit": 100,
            "opt_fields": "name,completed,due_on,permalink_url,custom_fields",
        }
        if offset:
            params["offset"] = offset
        url = f"https://app.asana.com/api/1.0/tasks?{urlencode(params)}"
        request = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {read_pat}",
            "Accept": "application/json",
        })
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
        tasks.extend(payload.get("data", []))
        next_page = payload.get("next_page") or {}
        offset = next_page.get("offset")
        if not offset:
            return tasks


class AsanaPlateSyncer:
    def __init__(self, store):
        self.store = store
        self.project_gid = os.environ.get("ASANA_PROJECT_GID", "")
        self.read_pat = os.environ.get("ASANA_READ_PAT", "")

    def sync_once(self):
        tasks = fetch_asana_tasks(self.project_gid, self.read_pat)
        records = []
        for task in tasks:
            name = str(task.get("name", "")).strip()
            identity = normalize_plate_name(name)
            canonical_key = identity.canonical_key if identity else None
            gate_due_on = task.get("due_on")
            est_hours = None
            assigned_printer = None
            for field in task.get("custom_fields", []) or []:
                if not isinstance(field, dict):
                    continue
                field_name = str(field.get("name", "")).lower()
                if field_name in ("est hours", "estimated hours", "hours"):
                    est_hours = _float_hours(field.get("number_value"))
                elif field_name in ("printer", "assigned printer", "printer assignment"):
                    enum_value = field.get("enum_value") or {}
                    assigned_printer = (
                        field.get("text_value")
                        or enum_value.get("name")
                        or assigned_printer
                    )
                elif field_name in ("3d print complete", "3d print complete gate"):
                    gate_due_on = field.get("date_value") or gate_due_on
            records.append({
                "gid": str(task["gid"]),
                "canonical_key": canonical_key,
                "name": name,
                "completed": bool(task.get("completed")),
                "due_on": task.get("due_on"),
                "gate_due_on": gate_due_on,
                "est_hours": est_hours,
                "assigned_printer": assigned_printer,
                "permalink_url": task.get("permalink_url"),
            })
        self.store.replace_asana_tasks(records)
        return len(records)


def start_stage2_sync(store):
    stop_event = threading.Event()
    drive = DrivePrintDbSyncer(store)
    asana = AsanaPlateSyncer(store)

    def poll():
        while not stop_event.is_set():
            if os.environ.get("DRIVE_PRINT_DB_SHEET_ID"):
                try:
                    count = drive.sync_once()
                    store.record_sync_result("drive", count=count)
                except Exception as error:
                    err_name = type(error).__name__
                    store.record_sync_result("drive", error=err_name)
                    logger.warning("Drive print DB sync failed (%s)", err_name)
            if os.environ.get("ASANA_PROJECT_GID") and os.environ.get("ASANA_READ_PAT"):
                try:
                    count = asana.sync_once()
                    store.record_sync_result("asana", count=count)
                except Exception as error:
                    err_name = type(error).__name__
                    store.record_sync_result("asana", error=err_name)
                    logger.warning("Asana plate sync failed (%s)", err_name)
            stop_event.wait(300)

    thread = threading.Thread(target=poll, name="stage2-read-sync", daemon=True)
    thread.start()
    return thread, stop_event
