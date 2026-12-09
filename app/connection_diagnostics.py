"""Fixed, public-safe explanations of passive MQTT connection state."""

from datetime import datetime, timezone

from app.printer_config import model_profile


STALE_REPORT_SECONDS = 120
CONNECTION_MESSAGES = {
    "connecting": ("Connecting", "Waiting for LAN MQTT on TCP 8883."),
    "missing_serial": ("Missing serial", "Complete the private config on the host, then restart the service."),
    "invalid_serial": ("Invalid serial", "Correct the serial in the private file, then restart the service."),
    "connection_failed": ("Connection failed", "Check power, the TCP 8883 route and TLS with the local diagnostic command."),
    "authentication_failed": ("Login rejected", "Verify the LAN access code and LAN MQTT access on the printer locally."),
    "broker_rejected": ("MQTT rejected", "The broker rejected the connection. Verify LAN MQTT support and firmware."),
    "subscribing": ("Subscribing", "MQTT login succeeded; waiting for the report subscription."),
    "subscription_failed": ("Subscription failed", "Verify the serial in the private file and LAN MQTT permissions."),
    "waiting_report": ("Awaiting report", "MQTT login succeeded. Verify the serial locally if no report arrives."),
    "request_failed": ("Status request failed", "P1S connected, but the initial full-status request failed. Waiting for a report."),
    "reporting": ("Reporting", "Printer telemetry is arriving."),
    "stale_report": ("Reports delayed", "No report for over two minutes. Displayed readings may be old; check printer connectivity."),
    "disconnected": ("Disconnected", "Connection lost. Automatic reconnect is active; check power and the TCP 8883 route."),
}


def connection_diagnostic(telemetry, model, now=None):
    now = now or datetime.now(timezone.utc)
    last_report = telemetry.get("last_updated")
    age = max(0, int((now - last_report).total_seconds())) if last_report else None
    code = telemetry.get("connection_code", "connecting")
    if telemetry.get("connected") and code == "reporting" and age is not None:
        if age > STALE_REPORT_SECONDS:
            code = "stale_report"
    if code not in CONNECTION_MESSAGES:
        code = "connecting"
    label, detail = CONNECTION_MESSAGES[code]
    if code == "waiting_report":
        if model_profile(model)[0] == "p1s":
            detail = "Subscribed; P1S full-status refresh requested. If no report arrives, verify the serial locally."
        else:
            detail = "Subscribed; waiting for passive reports. Verify the serial and LAN MQTT support locally."
    return {
        "code": code,
        "label": label,
        "detail": detail,
        "last_report_age_seconds": age,
    }
