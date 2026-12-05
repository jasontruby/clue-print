#!/usr/bin/env python3
"""Verify SEC-02, SEC-03, SEC-04, and non-root runtime against a local container."""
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
    """Verify SEC-04: host port 1984 (go2rtc) is not open."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        if s.connect_ex((host, port)) == 0:
            return ["SEC-04: Host port 1984 (go2rtc) is open"]
    return []


def check_camera_default_off(base_url=BASE_URL, opener=None):
    """Verify cameras default OFF, snapshot returns 403, and state POST is blocked."""
    open_url = opener or urllib.request.urlopen
    failures = []
    camera_state_body = ""

    try:
        with open_url(f"{base_url}/api/status/camera/state", timeout=3) as resp:
            camera_state_body = resp.read().decode("utf-8", "ignore")
            if resp.status != 200:
                failures.append(
                    f"Camera default-off check failed: GET /api/status/camera/state "
                    f"returned HTTP {resp.status} (expected 200)"
                )
            else:
                try:
                    parsed = json.loads(camera_state_body)
                except ValueError:
                    failures.append(
                        "Camera default-off check failed: GET /api/status/camera/state "
                        "returned invalid JSON"
                    )
                else:
                    if not isinstance(parsed, dict) or parsed.get("enabled") is not False:
                        failures.append(
                            "Camera default-off check failed: cameras must default to enabled=false"
                        )
    except Exception as e:
        failures.append(f"Camera default-off check failed: GET /api/status/camera/state error: {e}")

    try:
        with open_url(f"{base_url}/api/status/printers/11/camera/snapshot", timeout=3) as resp:
            failures.append(
                f"Camera default-off check failed: GET /api/status/printers/11/camera/snapshot "
                f"returned HTTP {resp.status} (expected 403)"
            )
    except urllib.error.HTTPError as e:
        if e.code != 403:
            failures.append(
                f"Camera default-off check failed: GET /api/status/printers/11/camera/snapshot "
                f"returned HTTP {e.code} (expected 403)"
            )
    except Exception as e:
        failures.append(
            f"Camera default-off check failed: GET /api/status/printers/11/camera/snapshot error: {e}"
        )

    post_request = urllib.request.Request(
        f"{base_url}/api/status/camera/state",
        data=b'{"enabled":true}',
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with open_url(post_request, timeout=3) as resp:
            failures.append(
                f"SEC-03: POST /api/status/camera/state returned HTTP {resp.status} "
                f"(expected 403/405)"
            )
    except urllib.error.HTTPError as e:
        if e.code not in (403, 405):
            failures.append(
                f"SEC-03: POST /api/status/camera/state returned HTTP {e.code} "
                f"(expected 403/405)"
            )
    except Exception as e:
        failures.append(f"SEC-03: POST /api/status/camera/state request error: {e}")

    return camera_state_body, failures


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
        check_non_root_user(container_name=container_name, run_cmd=run_cmd)
    )

    canaries = load_canaries(config_path=config_path)
    camera_state_body, camera_failures = check_camera_default_off(
        base_url=base_url,
        opener=opener,
    )
    failures.extend(camera_failures)
    status_body, history_bodies, api_failures = fetch_api_bodies(
        base_url=base_url,
        opener=opener,
    )
    failures.extend(api_failures)
    failures.extend(
        scan_canaries(
            canaries,
            "a status or history API response",
            status_body + "\n" + camera_state_body + "\n" + "\n".join(history_bodies),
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

    print("PASS: All SEC-02, SEC-03, and SEC-04 runtime checks succeeded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
