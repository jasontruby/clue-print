#!/usr/bin/env python3
"""Verify SEC-02, SEC-03, SEC-04, and non-root runtime against a local container."""
import json
import os
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE_URL = os.environ.get("AUDIT_BASE_URL", "http://127.0.0.1:8080")
CONTAINER_NAME = os.environ.get("AUDIT_CONTAINER_NAME", "clue-print")
CONFIG_PATH = Path(os.environ.get("AUDIT_CONFIG_PATH", "config/printers.example.json"))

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
    "/api/frame.jpeg",
    "/api/",
]

HISTORY_PATHS = (
    "/api/status/history/runs?page=1&page_size=10",
    "/api/status/history/events?page=1&page_size=10",
    "/api/status/history/export.csv?kind=runs",
    "/api/status/history/export.csv?kind=events",
)

CHILD_LOG_GLOBS = (
    "/var/log/supervisor/*.log",
    "/var/log/nginx/*.log",
)


def load_canaries(config_path=CONFIG_PATH):
    """Load dummy canary secrets from the example config plus the RTSP scheme."""
    data = json.loads(Path(config_path).read_text(encoding="utf-8"))
    printers = data.get("printers") if isinstance(data, dict) else data
    canaries = [
        p.get("access_code", "")
        for p in printers
        if isinstance(p, dict) and p.get("access_code")
    ] + [
        p.get("serial", "")
        for p in printers
        if isinstance(p, dict) and p.get("serial")
    ] + ["rtspx://"]
    return canaries


def scan_canaries(canaries, source_name, text):
    """Check text for canary leaks without ever echoing a secret in failures."""
    for canary in canaries:
        if canary and canary in text:
            return [f"SEC-02: Canary secret leaked in {source_name}"]
    return []


def check_blocked_paths(base_url=BASE_URL, opener=None):
    """Verify SEC-03 and SEC-04 forbidden routes return 403/404/405."""
    open_url = opener or urllib.request.urlopen
    failures = []
    for path in BLOCKED_PATHS:
        try:
            with open_url(f"{base_url}{path}", timeout=3) as resp:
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
    return failures


def check_go2rtc_port_closed(host="127.0.0.1", port=1984):
    """Verify SEC-04: retired go2rtc host port 1984 is not open."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        if s.connect_ex((host, port)) == 0:
            return ["SEC-04: Retired go2rtc host port 1984 is open"]
    return []


def check_go2rtc_absent(container_name=CONTAINER_NAME, run_cmd=None):
    """Verify SEC-04: unused go2rtc binary and config are absent from the container."""
    runner = run_cmd or subprocess.run
    try:
        result = runner(
            [
                "docker",
                "exec",
                container_name,
                "sh",
                "-c",
                "! command -v go2rtc >/dev/null 2>&1 && test ! -e /app/go2rtc.yaml",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [
            f"SEC-04: Could not confirm unused go2rtc artifacts are absent "
            f"({type(exc).__name__})"
        ]
    if result.returncode != 0:
        return ["SEC-04: Could not confirm unused go2rtc artifacts are absent"]
    return []


def fetch_api_bodies(base_url=BASE_URL, opener=None):
    """Fetch live status and history endpoints for SEC-02 scanning."""
    open_url = opener or urllib.request.urlopen
    failures = []
    try:
        status_body = (
            open_url(f"{base_url}/api/status/printers", timeout=3)
            .read()
            .decode("utf-8", "ignore")
        )
    except Exception as e:
        status_body = ""
        failures.append(f"Status endpoint check failed: {e}")

    history_bodies = []
    for history_path in HISTORY_PATHS:
        try:
            with open_url(f"{base_url}{history_path}", timeout=3) as response:
                if response.status != 200:
                    failures.append(
                        f"History endpoint check failed: {history_path} "
                        f"returned HTTP {response.status}"
                    )
                history_bodies.append(response.read().decode("utf-8", "ignore"))
        except Exception as e:
            failures.append(f"History endpoint check failed: {history_path}: {e}")

    return status_body, history_bodies, failures


def _child_log_shell_command(glob_pattern):
    """Build a POSIX sh snippet that reads matching files and tolerates empty globs."""
    return (
        f"for f in {glob_pattern}; do "
        'if [ -f "$f" ]; then cat "$f" || exit 1; printf "\\n"; fi; '
        "done"
    )


def read_docker_logs(container_name=CONTAINER_NAME, run_cmd=None):
    """Read `docker logs <container>` and fail closed on command failure."""
    runner = run_cmd or subprocess.run
    try:
        result = runner(
            ["docker", "logs", container_name],
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return "", [
            f"SEC-02: Failed to read docker logs for {container_name} "
            f"({type(exc).__name__})"
        ]

    if result.returncode != 0:
        return "", [
            f"SEC-02: Failed to read docker logs for {container_name} "
            f"(exit {result.returncode})"
        ]

    return (result.stdout or "") + "\n" + (result.stderr or ""), []


def read_container_child_logs(
    container_name=CONTAINER_NAME,
    log_globs=CHILD_LOG_GLOBS,
    run_cmd=None,
):
    """Read in-container child logs via `docker exec`, failing closed on errors."""
    runner = run_cmd or subprocess.run
    collected = {}
    failures = []

    for glob_pattern in log_globs:
        try:
            result = runner(
                [
                    "docker",
                    "exec",
                    container_name,
                    "sh",
                    "-c",
                    _child_log_shell_command(glob_pattern),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            failures.append(
                f"SEC-02: Failed to read container child logs ({glob_pattern}) "
                f"({type(exc).__name__})"
            )
            continue

        if result.returncode != 0:
            failures.append(
                f"SEC-02: Failed to read container child logs ({glob_pattern}) "
                f"(exit {result.returncode})"
            )
            continue

        collected[glob_pattern] = (result.stdout or "") + "\n" + (result.stderr or "")

    return collected, failures


def check_container_logs(
    canaries,
    container_name=CONTAINER_NAME,
    log_globs=CHILD_LOG_GLOBS,
    run_cmd=None,
):
    """Scan both `docker logs` and in-container child logs for canary leaks."""
    failures = []

    docker_logs_text, docker_log_errors = read_docker_logs(
        container_name=container_name,
        run_cmd=run_cmd,
    )
    failures.extend(docker_log_errors)
    if not docker_log_errors:
        failures.extend(scan_canaries(canaries, "container logs", docker_logs_text))

    child_logs, child_log_errors = read_container_child_logs(
        container_name=container_name,
        log_globs=log_globs,
        run_cmd=run_cmd,
    )
    failures.extend(child_log_errors)
    for glob_pattern, log_text in child_logs.items():
        failures.extend(
            scan_canaries(canaries, f"container child logs ({glob_pattern})", log_text)
        )

    return failures


def check_non_root_user(container_name=CONTAINER_NAME, run_cmd=None):
    """Verify the running container executes as a non-root UID."""
    runner = run_cmd or subprocess.run
    try:
        result = runner(
            ["docker", "exec", container_name, "id", "-u"],
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [
            f"Container least-privilege check failed: unable to read UID "
            f"({type(exc).__name__})"
        ]

    if result.returncode != 0:
        return [
            f"Container least-privilege check failed: `docker exec {container_name} "
            f"id -u` exited with status {result.returncode}"
        ]

    raw_uid = (result.stdout or "").strip()
    if not (raw_uid.isascii() and raw_uid.isdigit()):
        return [
            "Container least-privilege check failed: container UID is unreadable or non-numeric"
        ]

    if int(raw_uid) == 0:
        return [
            "Container least-privilege check failed: container is running as root (UID 0)"
        ]

    return []


def run_audit(
    base_url=BASE_URL,
    container_name=CONTAINER_NAME,
    config_path=CONFIG_PATH,
    opener=None,
    run_cmd=None,
):
    """Execute all runtime security checks and return a list of failure strings."""
    failures = []
    failures.extend(check_blocked_paths(base_url=base_url, opener=opener))
    failures.extend(check_go2rtc_port_closed())
    failures.extend(
        check_go2rtc_absent(container_name=container_name, run_cmd=run_cmd)
    )
    failures.extend(
        check_non_root_user(container_name=container_name, run_cmd=run_cmd)
    )

    canaries = load_canaries(config_path=config_path)
    status_body, history_bodies, api_failures = fetch_api_bodies(
        base_url=base_url,
        opener=opener,
    )
    failures.extend(api_failures)
    failures.extend(
        scan_canaries(
            canaries,
            "a status or history API response",
            status_body + "\n" + "\n".join(history_bodies),
        )
    )
    failures.extend(
        check_container_logs(
            canaries,
            container_name=container_name,
            run_cmd=run_cmd,
        )
    )
    return failures


def main():
    failures = run_audit()
    if failures:
        print("SECURITY AUDIT FAILED:")
        for failure in failures:
            print(f"  - {failure}")
        return 1

    print("PASS: All SEC-02, SEC-03, SEC-04, and non-root runtime checks succeeded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
