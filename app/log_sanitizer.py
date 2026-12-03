"""Global log redaction filter to enforce SEC-02 (zero secret leaks in logs)."""
import logging
import re
from typing import Iterable

RTSP_URL_RE = re.compile(r"rtspx?://\S+", re.IGNORECASE)
MQTT_SERIAL_RE = re.compile(r"device/[A-Za-z0-9_]+/(report|request)")
WEBHOOK_RE = re.compile(
    r"https?://\S*(webhook|hooks\.slack|discord\.com/api/webhooks)\S*",
    re.IGNORECASE,
)


class SecretRedactingFilter(logging.Filter):
    def __init__(self, secrets: Iterable[str]):
        super().__init__()
        self._literals = sorted(
            {s for s in secrets if isinstance(s, str) and s},
            key=len,
            reverse=True,
        )

    def _scrub(self, text: str) -> str:
        if not isinstance(text, str):
            return text
        text = RTSP_URL_RE.sub("[REDACTED_STREAM]", text)
        text = MQTT_SERIAL_RE.sub(r"device/[REDACTED]/\1", text)
        text = WEBHOOK_RE.sub("[REDACTED_WEBHOOK]", text)
        for secret in self._literals:
            text = text.replace(secret, "[REDACTED]")
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self._scrub(record.getMessage())
        record.args = ()
        if record.exc_info:
            record.exc_text = self._scrub(
                logging.Formatter().formatException(record.exc_info)
            )
            record.exc_info = None
        return True


def install_log_redaction(printers: list[dict]) -> None:
    """Register redaction filter on root, Werkzeug, Flask, and MQTT loggers."""
    secrets = []
    for p in printers:
        secrets.extend([p.get("access_code", ""), p.get("serial", "")])

    redactor = SecretRedactingFilter(secrets)
    for logger_name in (
        "",
        "werkzeug",
        "flask.app",
        "api.status_api",
        "__main__",
        "paho.mqtt",
        "paho.mqtt.client",
    ):
        logger = logging.getLogger(logger_name)
        logger.addFilter(redactor)
        for handler in logger.handlers:
            handler.addFilter(redactor)
