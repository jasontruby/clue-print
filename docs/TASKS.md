# Implementation Plan & Task Breakdown (Stage 1)

## Phase 0: Governance, Security Triage & Data Cleanup
- **T0.1 (Anthony):** Move Printer Inventory sheet to a restricted subfolder to stop company-wide (`escapology.com`) access-code exposure; delete obsolete `"TEMP - printer inventory v2/v3 staging"` copies.
- **T0.2 (Anthony):** Finalize remaining open decisions: UniFi firewall owner, cameras (off/snapshots/live -> TCP 322), viewer access (LAN kiosk vs basic auth), private GitHub org. *(Decision 3 — P1S `pushall` — is APPROVED.)*
- **T0.3 (Lydia):** Correct `Network` column for the six `192.168.1.x` printers (*Neptune, Uranus, EARTH, Jupiter, Venus, Mercury*), verify *HBK HeatBreak Kid* 8-char code, identify `192.168.1.221`, and separate bed-size columns.

## Phase 1: Host & Network Infrastructure (Cait)
- **T1.1:** Provision Beelink mini PC (Windows updates outside farm hours, no sleep/hibernate, BIOS restore on AC power loss, local admin account, Docker Desktop WSL 2 auto-start, Git).
- **T1.2:** Assign static DHCP reservation on Main (`192.168.2.x`) and create UniFi rule allowing Beelink IP only -> `192.168.1.0/24` and `192.168.6.0/24` on TCP `8883` (+ `322` only if cameras approved; keep `990` closed).
- **T1.3:** Verify `Test-NetConnection <IP> -Port 8883` succeeds on `1.x`, `2.x`, and `6.x`. Stop before software install.

## Phase 2: Private Fork & Security Hardening (Dev)
- **T2.1:** Initialize private fork at commit `255880c`, set `MAX_PRINTERS=unlimited` (per `CONSTRAINTS.md` OPS-01), remove `scripts/install-windows.ps1`.
- **T2.2:** Strip `/api/config/*`, `settings.html`, `setup.html`, and status mutation routes.
- **T2.3:** Isolate `go2rtc` (drop host port `1984`, block `/api/` in `nginx`, or disable in `supervisord.conf`).
- **T2.4:** Wire `app/log_sanitizer.py`, `app/status_serializer.py`, and read-only `config/printers.json` mount.
- **T2.5:** Wire `app/mqtt_pushall.py`, enforce `scripts/check_readonly_mqtt.py`, run `pytest` + Playwright 1080p 29-printer smoke test.

## Phase 3: Deployment, Verification & Go-Live
- **T3.1 (Cait + Dev):** Pull tagged image on Beelink, populate `config/printers.json` locally, run `scripts/lock_config_acl.ps1`, start container.
- **T3.2 (Dev + Cait):** Run live production verification matrix from a second LAN machine.
- **T3.3 (Anthony + Cait):** Decide post-migration Drive sheet code cleanup/rotation; launch shop TV kiosk.

## Phase 4: Persistent Printer History
- **T4.1:** Add a versioned SQLite schema for print runs, state events, and sanitized telemetry samples; persist it in a persistent Docker-managed volume (`history-data` mounted at `/app/data`).
- **T4.2:** Record lifecycle changes immediately and apply bounded sampling intervals; preserve active print runs across service restarts and enforce documented retention.
- **T4.3:** Add GET-only, parameterized, paginated history APIs and the dashboard History view without adding MQTT publish operations.
- **T4.4:** Add consistent backup/restore commands and granular Windows/Pi operator instructions; keep Google Workspace optional and outside the live write path.
- **T4.5:** Test canary-secret redaction, read-only routes, 29-printer volume, restart/backup/restore, retention, and History UI behavior before deployment.
- **T4.6:** Add filtered, spreadsheet-friendly CSV downloads for print runs and events; cap export size, neutralize formula cells, and document use.
- **T4.7:** Add an optional operator-run Google Workspace Shared Drive uploader for validated CSV exports; keep credentials on the host and never manage Drive permissions or schedule uploads.
- **T4.8:** Make operator pushes idempotent: serialize local runs, skip identical exports, update the matching filter snapshot, and fail closed on ambiguous Drive matches.
