"""Shared file-only configuration loading and conservative model guidance."""

import json


MODEL_PROFILES = {
    "P1S": (
        "p1s",
        "P1S: one approved info-only full-status request on connection. "
        "If reports never arrive, verify the serial and LAN access code locally. "
        "Status only; this model does not serve RTSP on TCP 322.",
    ),
    "X1C": ("passive", "X1C: passive MQTT reports; no full-status request is sent."),
    "X1E": ("passive", "X1E: passive MQTT reports; no full-status request is sent."),
    "H2D": ("passive", "H2D: passive MQTT reports; no full-status request is sent."),
    "H2C": ("passive", "H2C: passive MQTT reports; no full-status request is sent."),
    "X2D": ("passive", "X2D: passive MQTT reports; no full-status request is sent."),
}


def model_profile(model):
    """Profiles describe this application's behavior, not detected capabilities."""
    return MODEL_PROFILES.get(str(model).strip().upper(), (
        "generic",
        "Unrecognized model: passive MQTT only. Verify compatibility locally; "
        "no full-status request or camera connection is enabled.",
    ))


def valid_serial(serial):
    return bool(serial) and not any(
        char.isspace() or not char.isprintable() or char in "/+#" for char in serial
    )


def read_printer_config(path, max_printers=None):
    """Read config without including input values or file contents in errors."""
    try:
        with open(path, encoding="utf-8") as config_file:
            data = json.load(config_file)
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("Printer configuration must be valid UTF-8 JSON") from None

    printers = data.get("printers") if isinstance(data, dict) else data
    if not isinstance(printers, list):
        raise ValueError("Printer configuration must contain a list of printers")
    if max_printers is not None and len(printers) > max_printers:
        raise ValueError("Printer configuration exceeds MAX_PRINTERS")

    normalized = []
    seen_ids = set()
    required_fields = ("name", "model", "ip", "access_code")
    for index, printer in enumerate(printers, start=1):
        prefix = f"Record {index}"
        if not isinstance(printer, dict):
            raise ValueError(f"{prefix}: expected a printer object")
        for field in required_fields:
            if not isinstance(printer.get(field), str) or not printer[field].strip():
                raise ValueError(f"{prefix}: {field} must be a nonempty string")
        serial = printer.get("serial")
        if serial is not None and not isinstance(serial, str):
            raise ValueError(f"{prefix}: serial must be a string")

        printer_id = printer.get("id", index)
        if isinstance(printer_id, bool) or not isinstance(printer_id, (int, str)):
            raise ValueError(f"{prefix}: id must be a positive integer")
        try:
            printer_id = int(printer_id)
        except ValueError:
            raise ValueError(f"{prefix}: id must be a positive integer") from None
        if printer_id < 1:
            raise ValueError(f"{prefix}: id must be a positive integer")
        if printer_id in seen_ids:
            raise ValueError(f"{prefix}: duplicate id")
        seen_ids.add(printer_id)
        canonical_model = printer["model"].strip().upper()
        normalized.append({
            **printer,
            "id": printer_id,
            "model": canonical_model if canonical_model in MODEL_PROFILES else printer["model"],
        })
    return normalized
