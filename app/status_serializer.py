"""Strict allowlist serializer for read-only Status API responses (SEC-02)."""
import re
from typing import Iterable

SAFE_PRINTER_FIELDS = frozenset({
    "id",
    "name",
    "model",
    "online",
    "state",          # printing, idle, finished, paused, error, offline
    "job_name",
    "progress_pct",
    "remaining_mins",
    "eta",
    "nozzle_temp",
    "nozzle_target",
    "bed_temp",
    "bed_target",
    "ams_slots",
    "alerts",
    "last_updated",
    "connection",
    "is_down",
    "down_reason",
    "down_since",
    "location",
    "snapshot",
    "snapshot_url",
})
RTSP_URL = re.compile(r"rtspx?://\S+", re.IGNORECASE)


def _redact(value, secrets):
    if isinstance(value, str):
        value = RTSP_URL.sub("[REDACTED_STREAM]", value)
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[REDACTED]")
        return value
    if isinstance(value, list):
        return [_redact(item, secrets) for item in value]
    if isinstance(value, dict):
        return {
            _redact(key, secrets): _redact(item, secrets)
            for key, item in value.items()
        }
    return value


def sanitize_printer_status(raw: dict, secrets: Iterable[str] = ()) -> dict:
    """Return only UI-safe telemetry fields; drop all credentials and identifiers."""
    return {
        key: _redact(raw[key], secrets)
        for key in SAFE_PRINTER_FIELDS
        if key in raw
    }
