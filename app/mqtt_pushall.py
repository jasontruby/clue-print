"""Isolated, read-only MQTT pushall helper for Bambu P1S printers (SEC-01)."""
import json

PUSHALL_PAYLOAD = json.dumps({
    "pushing": {
        "sequence_id": "0",
        "command": "pushall",
        "version": 1,
        "push_target": 1,
    }
})


def request_p1s_full_status(client, serial: str, model: str) -> bool:
    """Send a single info-only pushall request for P1S units only."""
    if model.strip().upper() != "P1S" or not serial:
        return False

    topic = f"device/{serial}/request"
    # APPROVED:P1S_PUSHALL (Anthony Buonfiglio - info-only status refresh)
    result = client.publish(topic, PUSHALL_PAYLOAD, qos=0)
    if result.rc != 0:
        raise RuntimeError("Initial status request could not be queued")
    return True
