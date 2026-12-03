"""Strict allowlist serializer for read-only Status API responses (SEC-02)."""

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
})


def sanitize_printer_status(raw: dict) -> dict:
    """Return only UI-safe telemetry fields; drop all credentials and identifiers."""
    return {k: raw[k] for k in SAFE_PRINTER_FIELDS if k in raw}
