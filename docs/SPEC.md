# Specification: EPD 3D Print Farm Dashboard (Stage 1)

## 1. Objective & Context
Build and deploy a live, read-only status dashboard with a searchable historical record for the EPD print farm's **29 Bambu Lab printers** (10 P1S, 8 X1E, 2 H2D, 3 H2C, 6 X2D). Runs on a dedicated Beelink mini PC and is viewable on a shop TV or local browser without Grok Bot.

Stage 1 forks `neospektra/bambu-farm-monitor` (v3.4.0, commit `255880c`) and hardens it for read-only shop deployment.

## 2. Scope & Boundaries
* **In Scope:** Farm summary header, 29-printer status grid (online/offline, state, active job, progress, ETA, temps, AMS colors), searchable job/event history with local persistent storage and filtered spreadsheet-friendly CSV exports, optional operator-initiated CSV upload to a preconfigured Google Workspace Shared Drive, live alerts feed, security hardening, multi-subnet LAN MQTT (`192.168.1.x`, `192.168.2.x`, `192.168.6.x`), and Anthony-approved info-only P1S `pushall`.
* **Out of Scope (Stage 2):** Asana & 3D Print Database queues, weekly print-hour capacity math, automated scheduling/sync, Drive sharing-permission changes, printer control commands, and retired hardware (*Freddie Printz Jr.*).

## 3. Acceptance Criteria (Definition of Done)
- [ ] Private fork builds cleanly and passes `scripts/check_readonly_mqtt.py` (at most 1 approved P1S `pushall` call).
- [ ] `scripts/security_audit.py` confirms the unused `go2rtc` binary/configuration is absent and HTTP `403`/`404` on configuration/setup/mutation paths and retired streaming API paths (`/api/streams`, `/api/`).
- [ ] Port `1984` is unreachable from the LAN; TCP `990` remains closed in UniFi.
- [ ] Container logs and `/api/status/*` payloads contain zero access codes, serials, or `rtspx://` credential strings.
- [ ] All 24 active printers report live telemetry and the 5 down printers render offline cleanly.
- [ ] UI renders all 29 tiles cleanly at 1920x1080 on the shop TV without horizontal overflow.
- [ ] Sanitized print runs, lifecycle events, and rate-limited telemetry samples persist in a host-mounted SQLite database across container rebuilds and restarts.
- [ ] History is searchable by printer, date range, outcome/state, and job name through GET-only APIs and a dashboard History view.
- [ ] Filtered run and event exports download as spreadsheet-friendly CSV, protect text cells from formula execution, and have a documented row limit.
- [ ] An explicitly invoked host-side uploader can send only validated, sanitized history CSVs to a preconfigured Shared Drive folder; repeat pushes are idempotent snapshots, credentials stay on the host, and no sharing permissions are changed.
- [ ] Retention, consistent backup, and restore are documented and tested; the database and API contain no configured credentials, serials, IP addresses, RTSP URLs, or raw MQTT payloads.
