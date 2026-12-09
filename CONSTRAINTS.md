# CONSTRAINTS.md — EPD 3D Print Farm Dashboard (Stage 1)

This document is the binding engineering contract for the private fork of `neospektra/bambu-farm-monitor` (pinned to v3.4.0, commit `255880c`). Every pull request, container build, and deployment—whether authored by a human or an AI agent—must satisfy these invariants. **No constraint may be relaxed, bypassed, or deferred without written approval from Anthony Buonfiglio.**

## 1. Security & Read-Only Invariants (Hard Stops)

| ID | Constraint | Verification Gate |
| :--- | :--- | :--- |
| **SEC-01** | **Read-Only MQTT (Approved P1S `pushall` Exception):** The codebase must contain **at most one** MQTT `.publish()` call, strictly scoped to P1S printers sending the info-only `{"pushing": {"command": "pushall"}}` payload on `device/<serial>/request` (approved by Anthony Buonfiglio). Zero print-control, file-transfer, or settings-mutation publishes are permitted. | Automated AST build gate (`scripts/check_readonly_mqtt.py`) verifies at most one `.publish()` call exists, carries `# APPROVED:P1S_PUSHALL`, and resides exclusively in `app/mqtt_pushall.py`. |
| **SEC-02** | **Zero Credential Exposure:** Printer access codes, serial numbers, and `rtspx://` stream URLs must never appear in git history, API JSON responses, `stdout`/`stderr` container logs, error tracebacks, chat, email, or Drive docs. | `scripts/security_audit.py` scans `/api/status/*` and container logs for dummy canary secrets; `.gitignore` blocks all local config/backup files. |
| **SEC-03** | **No Web-Based Config or Mutation Surfaces:** All `/api/config/*` routes (`/printers`, `/export`, `/import`, `/bulk`, `POST`/`PUT`/`DELETE`), `settings.html`, `setup.html`, `POST /api/status/reconnect`, `/api/status/mqtt-test/<id>`, and `scripts/install-windows.ps1` must be removed or disabled. | Smoke test against `http://<host>:8080` asserts HTTP `403` or `404` on every listed route. |
| **SEC-04** | **Streaming-Service Isolation:** Unused `go2rtc` binary/configuration is removed from the current image. Port `1984` must never be published to the host, and `nginx` must not proxy `go2rtc`'s `/api/` endpoint. If ever reintroduced, `go2rtc` must bind exclusively to container `127.0.0.1`; when cameras are disabled it must not run under `supervisord`. | Image artifact audit + `docker-compose.yml` port audit + LAN check confirming port `1984` is closed and `/api/` returns `403`/`404`. |
| **SEC-05** | **File-Only Local Secrets:** Printer definitions are loaded strictly from a host-mounted read-only file (`./config/printers.json`) on the Beelink, restricted via Windows NTFS ACLs (`scripts/lock_config_acl.ps1`) to the dashboard service/admin account and `SYSTEM`. | Container starts using only mounted read-only config; no interactive setup wizard exists. |

## 2. Network & Infrastructure Boundaries

* **NET-01 (Port 990 Permanently Closed):** TCP `990` (FTPS) must never be opened in UniFi or referenced in container configs.
* **NET-02 (Least-Privilege Firewall):** UniFi cross-subnet rules must permit traffic **only from the Beelink's static DHCP IP** on Main (`192.168.2.x`) to `192.168.1.0/24` and `192.168.6.0/24` on **TCP `8883`** (LAN MQTT TLS) plus established/related return traffic.
* **NET-03 (Conditional Video Port):** **TCP `322`** (RTSP) may be opened only if Anthony explicitly approves cameras; P1S units do not serve RTSP on `322` and must degrade gracefully to status-only tiles.
* **NET-04 (IP Is Source of Truth):** Subnet routing and grouping must be derived from each printer's IP address (`1.x` Default, `2.x` Main, `6.x` Print Farm), never from unverified spreadsheet labels.

## 3. Scale, Data & Operational Guardrails

* **OPS-01 (Unbounded Pool):** The printer pool has no size cap. `MAX_PRINTERS` must be `unlimited` in `docker-compose.yml` so every configured active/down printer loads without truncation.
* **OPS-02 (Retired Hardware Exclusion):** *Freddie Printz Jr.* is permanently excluded from config and UI.
* **OPS-03 (Graceful Offline Handling):** Down or unreachable printers must render as `Offline`/`Down` without blocking MQTT polling for the remaining active printers or crashing the UI.
* **OPS-04 (Unattended Host Resilience):** Beelink runs with sleep/hibernate disabled, BIOS "Restore on AC power loss" enabled, Windows Updates scheduled outside farm hours (Mon 9:30 AM–6:00 PM, Tue–Fri 9:30 AM–8:00 PM), and Docker Desktop (WSL 2) auto-starting at sign-in.
* **OPS-05 (External System Boundaries):** No automated writes to UniFi, Bambu accounts, Drive sharing permissions, or Asana are permitted in Stage 1. An operator may explicitly run the host-side history uploader to create or update a CSV snapshot in an administrator-provisioned Google Workspace Shared Drive folder; the uploader must not change sharing permissions, run on a schedule, append rows, or transmit printer credentials. It must serialize local runs, use a stable export identity to skip unchanged pushes or update the matching snapshot, and fail closed on ambiguous matches. Only one host/operator may push to a given target folder at a time.
* **OPS-06 (Historical Data Durability):** Sanitized printer events and telemetry samples must be stored in a persistent host-mounted database, survive container recreation, and be searchable through read-only dashboard routes. The database must not contain printer access codes, serials, IP addresses, RTSP URLs, or raw MQTT payloads. Sample and event retention must be bounded and documented.
