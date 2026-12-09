"""Localhost-only guided setup wizard for config/printers.json (Path B).

This standalone utility runs ONLY when explicitly invoked by a local operator
(never exposed on the production dashboard port 8080, keeping SEC-03 and SEC-05
intact). It binds strictly to 127.0.0.1 by default, accepts any private RFC1918
LAN IPv4 address, keeps access codes and serials write-only (SEC-02), and reuses
the single approved read-only P1S pushall helper for live connection tests (SEC-01).
"""

import argparse
import csv
import io
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import ssl
import sys
from threading import Event, RLock, Timer

from flask import Flask, Response, jsonify, request
import paho.mqtt.client as mqtt
from waitress import serve

from app.mqtt_pushall import request_p1s_full_status
from app.printer_config import MODEL_PROFILES, model_profile, read_printer_config, valid_serial
from app.printer_diagnostics import (
    MQTT_PORT,
    approved_subnet,
    approved_target,
    bounded_timeout,
    discover,
    inspect_printers,
)
from app.setup_wizard_ui import render_wizard_html


logger = logging.getLogger("app.setup_wizard")

DEFAULT_CONFIG_PATH = "/app/config/printers.json"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8081

MODEL_GUIDE = [
    {
        "code": "P1S",
        "title": "Bambu Lab P1S",
        "protocol": "Approved info-only pushall on connect",
        "screen_steps": [
            "Open Settings (gear icon) -> WLAN on the P1S screen.",
            "Enable LAN Only Mode (or check WLAN details) to read the IP Address and 8-character Access Code.",
            "Open Settings -> Device to copy the Serial Number (usually starts with 01P...).",
        ],
    },
    {
        "code": "X1E",
        "title": "Bambu Lab X1E",
        "protocol": "Passive read-only MQTT",
        "screen_steps": [
            "Tap Settings -> Network on the X1E touchscreen to read the wired/Wi-Fi IP Address and Access Code.",
            "Tap Settings -> Device to copy the Serial Number (usually starts with 03W...).",
        ],
    },
    {
        "code": "X1C",
        "title": "Bambu Lab X1C",
        "protocol": "Passive read-only MQTT",
        "screen_steps": [
            "Tap Settings -> Network -> LAN Only Mode (or Network details) for the IP Address and Access Code.",
            "Tap Settings -> Device to copy the Serial Number (usually starts with 00M...).",
        ],
    },
    {
        "code": "H2D",
        "title": "Bambu Lab H2D",
        "protocol": "Passive read-only MQTT",
        "screen_steps": [
            "Tap Settings -> Network on the H2D touchscreen to read the IP Address and LAN Access Code.",
            "Tap Settings -> Device -> Serial Number to copy the printer serial.",
        ],
    },
    {
        "code": "H2C",
        "title": "Bambu Lab H2C",
        "protocol": "Passive read-only MQTT",
        "screen_steps": [
            "Tap Settings -> Network on the H2C touchscreen to read the IP Address and LAN Access Code.",
            "Tap Settings -> Device -> Serial Number to copy the printer serial.",
        ],
    },
    {
        "code": "X2D",
        "title": "Bambu Lab X2D",
        "protocol": "Passive read-only MQTT",
        "screen_steps": [
            "Tap Settings -> Network on the printer touchscreen to read the IP Address and LAN Access Code.",
            "Tap Settings -> Device to copy the Serial Number.",
        ],
    },
    {
        "code": "OTHER",
        "title": "Other Bambu Model",
        "protocol": "Passive read-only MQTT (generic)",
        "screen_steps": [
            "Open the printer's Network settings to copy its private LAN IPv4 address and 8-character Access Code.",
            "Open Device / About settings to copy the printer's Serial Number.",
        ],
    },
]


def _clean_text(value, max_len=80):
    if not isinstance(value, str):
        return ""
    cleaned = "".join(" " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in value).strip()
    return cleaned[:max_len]


def mask_serial(serial):
    """Return a non-sensitive display hint without exposing the full serial."""
    text = str(serial or "").strip()
    if len(text) < 5:
        return ""
    return f"••••{text[-4:]}"


def is_dummy_record(printer):
    serial = str(printer.get("serial") or "").upper()
    code = str(printer.get("access_code") or "").upper()
    ip = str(printer.get("ip") or "")
    return serial.startswith("DUMMY") or code.startswith("DUMMY") or ip.startswith("192.0.2.")


def sanitize_wizard_printer(printer):
    """Never return access codes or full serial numbers in any HTTP response (SEC-02)."""
    return {
        "id": int(printer["id"]),
        "name": str(printer.get("name") or ""),
        "model": str(printer.get("model") or ""),
        "ip": str(printer.get("ip") or ""),
        "location": str(printer.get("location") or ""),
        "has_access_code": bool(str(printer.get("access_code") or "").strip()),
        "has_serial": bool(str(printer.get("serial") or "").strip()),
        "serial_hint": mask_serial(printer.get("serial")),
        "is_dummy": is_dummy_record(printer),
    }


def load_raw_printers(config_path):
    path = Path(config_path)
    if not path.exists():
        return []
    return read_printer_config(path)


def save_raw_printers(config_path, printers):
    path = Path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(printers, key=lambda item: int(item["id"]))
    serialized = json.dumps(ordered, indent=2, ensure_ascii=True) + "\n"
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp_path.write_text(serialized, encoding="utf-8")
    try:
        os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    os.replace(tmp_path, path)


def validate_printer_input(payload, existing_printers, *, editing_id=None):
    """Validate and normalize one printer record without echoing secrets."""
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")

    existing_record = None
    if editing_id is not None:
        existing_record = next(
            (item for item in existing_printers if int(item["id"]) == int(editing_id)),
            None,
        )
        if existing_record is None:
            raise KeyError("Printer not found")

    name = _clean_text(payload.get("name"), max_len=80)
    if not name:
        raise ValueError("Printer name is required")
    name_key = "".join(ch for ch in name.lower() if ch.isalnum())
    if name_key == "freddieprintzjr":
        raise ValueError("Retired hardware (Freddie Printz Jr.) cannot be added (OPS-02)")

    raw_model = _clean_text(payload.get("model"), max_len=40)
    if not raw_model:
        raise ValueError("Printer model is required")
    canonical_model = raw_model.upper()
    model = canonical_model if canonical_model in MODEL_PROFILES else raw_model

    raw_ip = _clean_text(payload.get("ip"), max_len=64)
    try:
        ip = approved_target(raw_ip)
    except ValueError:
        raise ValueError(
            "IP must be a valid private LAN IPv4 host address (10.x, 172.16-31.x, or 192.168.x)"
        ) from None

    raw_serial = payload.get("serial")
    if isinstance(raw_serial, str) and raw_serial.strip():
        serial = raw_serial.strip()
    elif existing_record is not None:
        serial = str(existing_record.get("serial") or "").strip()
    else:
        serial = ""
    if not valid_serial(serial):
        raise ValueError("Serial number is required and must contain only printable non-whitespace characters without / + #")
    if serial.upper().startswith("DUMMY"):
        raise ValueError("Replace example DUMMY serial with the printer's real serial number")

    raw_code = payload.get("access_code")
    if isinstance(raw_code, str) and raw_code != "":
        if raw_code != raw_code.strip():
            raise ValueError("Access code must not have leading or trailing spaces")
        access_code = raw_code
    elif existing_record is not None:
        access_code = str(existing_record.get("access_code") or "")
    else:
        access_code = ""
    if not access_code:
        raise ValueError("LAN Access Code is required")
    if access_code.upper().startswith("DUMMY"):
        raise ValueError("Replace example DUMMY access code with the printer's real LAN access code")

    for other in existing_printers:
        other_id = int(other["id"])
        if editing_id is not None and other_id == int(editing_id):
            continue
        if str(other.get("ip") or "") == ip:
            raise ValueError(f"IP address is already assigned to printer #{other_id} ({other.get('name')})")
        if str(other.get("serial") or "").strip() == serial:
            raise ValueError(f"Serial number is already assigned to printer #{other_id} ({other.get('name')})")

    location = _clean_text(payload.get("location"), max_len=40)
    next_id = (
        int(editing_id)
        if editing_id is not None
        else max((int(item["id"]) for item in existing_printers), default=0) + 1
    )
    record = {
        "id": next_id,
        "name": name,
        "model": model,
        "ip": ip,
        "serial": serial,
        "access_code": access_code,
    }
    if location:
        record["location"] = location
    return record


def parse_bulk_csv(text, existing_printers):
    """Parse pasted CSV/TSV lines: Name, Model, IP, Serial, AccessCode[, Location]."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Paste at least one row in the format: Name, Model, IP, Serial, AccessCode")
    lines = [line for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
    if not lines:
        raise ValueError("No printer rows found")
    delimiter = "\t" if ("\t" in lines[0] and "," not in lines[0]) else ","
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)

    simulated = list(existing_printers)
    valid_records = []
    errors = []
    for row_index, row in enumerate(reader, start=1):
        cells = [cell.strip() for cell in row]
        if not any(cells):
            continue
        if row_index == 1 and cells[0].lower() in ("name", "printer", "printer_name"):
            continue
        if len(cells) < 5:
            errors.append({
                "row": row_index,
                "error": "Expected at least 5 columns: Name, Model, IP, Serial, AccessCode",
            })
            continue
        payload = {
            "name": cells[0],
            "model": cells[1],
            "ip": cells[2],
            "serial": cells[3],
            "access_code": cells[4],
            "location": cells[5] if len(cells) > 5 else "",
        }
        try:
            record = validate_printer_input(payload, simulated)
        except ValueError as error:
            errors.append({"row": row_index, "error": str(error)})
        else:
            simulated.append(record)
            valid_records.append(record)
    return valid_records, errors


def test_printer_connection(ip, serial, access_code, model, timeout=5.0):
    """Run a bounded read-only TLS+MQTT handshake to verify printer credentials (SEC-01/SEC-02)."""
    target_ip = approved_target(ip)
    if not valid_serial(serial):
        raise ValueError("Serial number is missing or invalid")
    if not isinstance(access_code, str) or not access_code.strip():
        raise ValueError("Access code is required for a live MQTT test")
    wait_seconds = bounded_timeout(timeout)

    # First check raw TCP + TLS so unreachable/refused errors are classified cleanly and fast.
    stage = "TCP"
    try:
        with socket.create_connection((target_ip, MQTT_PORT), timeout=min(wait_seconds, 3.0)) as conn:
            stage = "TLS"
            tls_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            tls_ctx.check_hostname = False
            tls_ctx.verify_mode = ssl.CERT_NONE
            with tls_ctx.wrap_socket(conn, server_hostname=target_ip):
                pass
    except (TimeoutError, socket.timeout):
        return {
            "ok": False,
            "code": "timeout",
            "label": "Printer unreachable",
            "detail": f"{stage} timed out on port 8883. Verify printer power, Wi-Fi/Ethernet, and LAN routing.",
        }
    except ConnectionRefusedError:
        return {
            "ok": False,
            "code": "refused",
            "label": "Port 8883 refused",
            "detail": "TCP 8883 was refused. Check that this IP belongs to the printer and LAN MQTT is enabled.",
        }
    except ssl.SSLError:
        return {
            "ok": False,
            "code": "tls_failed",
            "label": "TLS handshake failed",
            "detail": "TCP 8883 opened, but TLS failed. Verify printer firmware and LAN MQTT support.",
        }
    except OSError:
        return {
            "ok": False,
            "code": "connection_failed",
            "label": "Network error",
            "detail": "Unable to reach the printer from this host. Check subnet routing and local firewall.",
        }

    done = Event()
    result = {
        "ok": False,
        "code": "timeout",
        "label": "Timed out waiting for MQTT login",
        "detail": "TLS connected, but the printer did not complete MQTT login in time.",
    }
    state = {"sub_ok": False}

    def on_connect(client, _userdata, _flags, rc):
        if rc in (4, 5):
            result.update({
                "ok": False,
                "code": "authentication_failed",
                "label": "Login rejected",
                "detail": "The printer rejected the LAN Access Code. Re-check the 8-character code on the printer screen.",
            })
            done.set()
            return
        if rc != 0:
            result.update({
                "ok": False,
                "code": "broker_rejected",
                "label": f"Broker rejected connection (rc={rc})",
                "detail": "Verify LAN Only Mode / Developer Mode settings on the printer.",
            })
            done.set()
            return
        sub_rc, _mid = client.subscribe(f"device/{serial}/report")
        if sub_rc != 0:
            result.update({
                "ok": False,
                "code": "subscription_failed",
                "label": "Subscription failed",
                "detail": "MQTT login succeeded, but subscribing to the status topic failed. Verify the Serial Number.",
            })
            done.set()
            return
        try:
            request_p1s_full_status(client, serial=serial, model=model)
        except (OSError, ValueError, RuntimeError):
            result.update({
                "ok": False,
                "code": "request_failed",
                "label": "P1S status request failed",
                "detail": "MQTT login succeeded, but the initial P1S status request could not be queued.",
            })
            done.set()

    def on_subscribe(_client, _userdata, _mid, granted_qos):
        if granted_qos and all(qos in (0, 1, 2) for qos in granted_qos):
            state["sub_ok"] = True

    def on_message(_client, _userdata, message):
        try:
            payload = json.loads(message.payload)
            print_data = payload.get("print")
        except (ValueError, AttributeError):
            return
        if not isinstance(print_data, dict) or not print_data:
            return
        gcode_state = str(print_data.get("gcode_state") or "ONLINE").upper()
        result.update({
            "ok": True,
            "code": "connected_reporting",
            "label": "Connected & receiving telemetry",
            "detail": f"Read-only MQTT verified. Live printer state reported: {gcode_state}.",
            "reported_state": gcode_state,
        })
        done.set()

    client = mqtt.Client(client_id=f"clue_print_wizard_{secrets.token_hex(4)}")
    client.username_pw_set("bblp", access_code)
    tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls_context.check_hostname = False
    tls_context.verify_mode = ssl.CERT_NONE
    client.tls_set_context(tls_context)
    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message

    try:
        client.connect(target_ip, MQTT_PORT, keepalive=15)
        client.loop_start()
        done.wait(timeout=wait_seconds)
    except (OSError, ValueError, RuntimeError):
        return {
            "ok": False,
            "code": "connection_failed",
            "label": "MQTT connection failed",
            "detail": "Could not complete the MQTT session. Check IP, Access Code, and firmware.",
        }
    finally:
        try:
            client.loop_stop()
            client.disconnect()
        except (OSError, RuntimeError):
            pass

    if not done.is_set() and state["sub_ok"]:
        return {
            "ok": True,
            "code": "connected_waiting_report",
            "label": "Connected (waiting for report)",
            "detail": (
                "MQTT login and topic subscription succeeded. No status packet arrived within "
                f"{int(wait_seconds)}s—confirm the Serial Number matches the printer screen if cards stay silent."
            ),
        }
    return result


def create_wizard_app(config_path=DEFAULT_CONFIG_PATH, *, shutdown_callback=None):
    """Build the isolated localhost setup wizard Flask app."""
    app = Flask(__name__)
    csrf_token = secrets.token_urlsafe(24)
    lock = RLock()
    config_file = Path(config_path)

    def _require_csrf():
        if request.headers.get("X-Wizard-Token") != csrf_token:
            return jsonify({"error": "Invalid or missing wizard session token"}), 403
        return None

    def _state_payload():
        with lock:
            printers = load_raw_printers(config_file)
        issues = inspect_printers(printers) if printers else []
        return {
            "config_path": str(config_file),
            "printers": [sanitize_wizard_printer(item) for item in printers],
            "count": len(printers),
            "dummy_count": sum(1 for item in printers if is_dummy_record(item)),
            "issues": [
                {"record": idx, "severity": sev, "message": msg}
                for idx, sev, msg in issues
            ],
            "models": MODEL_GUIDE,
        }

    @app.get("/")
    def index():
        html = render_wizard_html(csrf_token)
        response = Response(html, content_type="text/html; charset=utf-8")
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.get("/api/wizard/state")
    def get_state():
        try:
            return jsonify(_state_payload())
        except ValueError as error:
            return jsonify({"error": str(error)}), 400

    @app.post("/api/wizard/printers")
    def add_printer():
        denied = _require_csrf()
        if denied:
            return denied
        payload = request.get_json(silent=True)
        with lock:
            try:
                printers = load_raw_printers(config_file)
                record = validate_printer_input(payload, printers)
                printers.append(record)
                save_raw_printers(config_file, printers)
            except ValueError as error:
                return jsonify({"error": str(error)}), 400
            except OSError:
                return jsonify({"error": "Unable to write configuration file"}), 500
        return jsonify({
            "printer": sanitize_wizard_printer(record),
            "state": _state_payload(),
        }), 201

    @app.put("/api/wizard/printers/<int:printer_id>")
    def update_printer(printer_id):
        denied = _require_csrf()
        if denied:
            return denied
        payload = request.get_json(silent=True)
        with lock:
            try:
                printers = load_raw_printers(config_file)
                record = validate_printer_input(payload, printers, editing_id=printer_id)
                updated = [
                    record if int(item["id"]) == printer_id else item
                    for item in printers
                ]
                save_raw_printers(config_file, updated)
            except KeyError:
                return jsonify({"error": "Printer not found"}), 404
            except ValueError as error:
                return jsonify({"error": str(error)}), 400
            except OSError:
                return jsonify({"error": "Unable to write configuration file"}), 500
        return jsonify({
            "printer": sanitize_wizard_printer(record),
            "state": _state_payload(),
        })

    @app.delete("/api/wizard/printers/<int:printer_id>")
    def delete_printer(printer_id):
        denied = _require_csrf()
        if denied:
            return denied
        with lock:
            try:
                printers = load_raw_printers(config_file)
                remaining = [item for item in printers if int(item["id"]) != printer_id]
                if len(remaining) == len(printers):
                    return jsonify({"error": "Printer not found"}), 404
                save_raw_printers(config_file, remaining)
            except ValueError as error:
                return jsonify({"error": str(error)}), 400
            except OSError:
                return jsonify({"error": "Unable to write configuration file"}), 500
        return jsonify({"deleted": printer_id, "state": _state_payload()})

    @app.post("/api/wizard/clear-dummies")
    def clear_dummies():
        denied = _require_csrf()
        if denied:
            return denied
        with lock:
            try:
                printers = load_raw_printers(config_file)
                kept = [item for item in printers if not is_dummy_record(item)]
                removed = len(printers) - len(kept)
                save_raw_printers(config_file, kept)
            except ValueError as error:
                return jsonify({"error": str(error)}), 400
            except OSError:
                return jsonify({"error": "Unable to write configuration file"}), 500
        return jsonify({"removed": removed, "state": _state_payload()})

    @app.post("/api/wizard/bulk-import")
    def bulk_import():
        denied = _require_csrf()
        if denied:
            return denied
        body = request.get_json(silent=True) or {}
        text = body.get("text", "")
        dry_run = bool(body.get("dry_run", False))
        with lock:
            try:
                existing = load_raw_printers(config_file)
                valid_records, errors = parse_bulk_csv(text, existing)
                if not dry_run and valid_records and not errors:
                    save_raw_printers(config_file, existing + valid_records)
            except ValueError as error:
                return jsonify({"error": str(error)}), 400
            except OSError:
                return jsonify({"error": "Unable to write configuration file"}), 500
        return jsonify({
            "dry_run": dry_run,
            "valid_count": len(valid_records),
            "preview": [sanitize_wizard_printer(item) for item in valid_records],
            "errors": errors,
            "imported": (not dry_run and bool(valid_records) and not errors),
            "state": _state_payload(),
        })

    @app.post("/api/wizard/test")
    def test_connection():
        denied = _require_csrf()
        if denied:
            return denied
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"error": "JSON body is required"}), 400
        printer_id = body.get("printer_id")
        existing_record = None
        if printer_id is not None:
            with lock:
                printers = load_raw_printers(config_file)
            existing_record = next(
                (item for item in printers if int(item["id"]) == int(printer_id)),
                None,
            )
            if existing_record is None:
                return jsonify({"error": "Printer not found"}), 404

        ip = _clean_text(body.get("ip"), max_len=64) or (
            existing_record.get("ip", "") if existing_record else ""
        )
        model = _clean_text(body.get("model"), max_len=40) or (
            existing_record.get("model", "") if existing_record else "P1S"
        )
        serial = str(body.get("serial") or "").strip() or (
            str(existing_record.get("serial") or "").strip() if existing_record else ""
        )
        access_code = str(body.get("access_code") or "") or (
            str(existing_record.get("access_code") or "") if existing_record else ""
        )
        try:
            outcome = test_printer_connection(ip, serial, access_code, model)
        except ValueError as error:
            return jsonify({"error": str(error)}), 400
        return jsonify(outcome)

    @app.post("/api/wizard/discover")
    def discover_subnet():
        denied = _require_csrf()
        if denied:
            return denied
        body = request.get_json(silent=True) or {}
        subnet = _clean_text(body.get("subnet"), max_len=32)
        try:
            approved_subnet(subnet)
            results = discover(subnet, source_ip=None, timeout=1.2)
        except ValueError as error:
            return jsonify({"error": str(error)}), 400
        with lock:
            existing_ips = {str(item.get("ip") or "") for item in load_raw_printers(config_file)}
        candidates = [
            {"ip": ip, "already_configured": ip in existing_ips}
            for ip, (code, _detail) in results
            if code == "tcp_open"
        ]
        return jsonify({
            "subnet": subnet,
            "scanned": len(results),
            "candidates": candidates,
        })

    @app.post("/api/wizard/finish")
    def finish_wizard():
        denied = _require_csrf()
        if denied:
            return denied
        state = _state_payload()
        if shutdown_callback is not None:
            Timer(0.35, shutdown_callback).start()
        return jsonify({"closing": shutdown_callback is not None, "state": state})

    app.config["WIZARD_CSRF_TOKEN"] = csrf_token
    return app


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Localhost-only guided setup wizard for Clue-Print config/printers.json"
    )
    parser.add_argument("--config", default=os.environ.get("CLUE_CONFIG_PATH", DEFAULT_CONFIG_PATH))
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--allow-docker-publish",
        action="store_true",
        help="Bind 0.0.0.0 inside a container when host port mapping is restricted to 127.0.0.1",
    )
    args = parser.parse_args(argv)
    bind_host = "0.0.0.0" if args.allow_docker_publish else DEFAULT_HOST

    def _shutdown():
        os._exit(0)

    app = create_wizard_app(args.config, shutdown_callback=_shutdown)
    print(f"Clue-Print Guided Setup Wizard listening on http://127.0.0.1:{args.port}/", flush=True)
    print("Keep this wizard local only. Click 'Finish & Apply' in the browser when done.", flush=True)
    serve(
        app,
        host=bind_host,
        port=args.port,
        threads=4,
        ident=None,
        expose_tracebacks=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
