#!/usr/bin/env python3
"""Verify SEC-02, SEC-03, and SEC-04 against a running local container."""
import json
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE_URL = "http://127.0.0.1:8080"
CONTAINER_NAME = "clue-print"
CONFIG_PATH = Path("config/printers.example.json")

BLOCKED_PATHS = [
    "/api/config/printers",
    "/api/config/export",
    "/api/config/import",
    "/api/config/bulk",
    "/settings.html",
    "/setup.html",
    "/api/status/reconnect",
    "/api/status/mqtt-test/1",
    "/api/streams",
    "/api/",
]

failures = []

for path in BLOCKED_PATHS:
    try:
        with urllib.request.urlopen(f"{BASE_URL}{path}", timeout=3) as resp:
            failures.append(
                f"SEC-03/04: {path} returned HTTP {resp.status} (expected 403/404)"
            )
    except urllib.error.HTTPError as e:
        if e.code not in (403, 404, 405):
            failures.append(
                f"SEC-03/04: {path} returned HTTP {e.code} (expected 403/404)"
            )
    except Exception as e:
        failures.append(f"SEC-03/04: {path} request error: {e}")

with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
    s.settimeout(1.0)
    if s.connect_ex(("127.0.0.1", 1984)) == 0:
        failures.append("SEC-04: Retired go2rtc host port 1984 is open")

streaming_artifacts = subprocess.run(
    ["docker", "exec", CONTAINER_NAME, "sh", "-c",
     "! command -v go2rtc >/dev/null 2>&1 && test ! -e /app/go2rtc.yaml"],
    capture_output=True,
    text=True,
    check=False,
)
if streaming_artifacts.returncode != 0:
    failures.append("SEC-04: Could not confirm unused go2rtc artifacts are absent")

printers = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
canaries = (
    [p["access_code"] for p in printers]
    + [p["serial"] for p in printers]
    + ["rtspx://"]
)

try:
    status_body = (
        urllib.request.urlopen(f"{BASE_URL}/api/status/printers", timeout=3)
        .read()
        .decode("utf-8", "ignore")
    )
except Exception as e:
    status_body = ""
    failures.append(f"Status endpoint check failed: {e}")

history_bodies = []
for history_path in (
    "/api/status/history/runs?page=1&page_size=10",
    "/api/status/history/events?page=1&page_size=10",
    "/api/status/history/export.csv?kind=runs",
    "/api/status/history/export.csv?kind=events",
):
    try:
        with urllib.request.urlopen(
            f"{BASE_URL}{history_path}", timeout=3
        ) as response:
            if response.status != 200:
                failures.append(
                    f"History endpoint check failed: {history_path} "
                    f"returned HTTP {response.status}"
                )
            history_bodies.append(response.read().decode("utf-8", "ignore"))
    except Exception as e:
        failures.append(f"History endpoint check failed: {history_path}: {e}")

logs = subprocess.run(
    ["docker", "logs", CONTAINER_NAME],
    capture_output=True,
    text=True,
    check=False,
)
combined_logs = logs.stdout + "\n" + logs.stderr

for canary in canaries:
    if canary and canary in status_body + "\n" + "\n".join(history_bodies):
        failures.append("SEC-02: Canary secret leaked in a status or history API response")
    if canary and canary in combined_logs:
        failures.append("SEC-02: Canary secret leaked in container logs")

if failures:
    print("SECURITY AUDIT FAILED:")
    for f in failures:
        print(f"  - {f}")
    sys.exit(1)

print("PASS: All SEC-02, SEC-03, and SEC-04 runtime checks succeeded.")
