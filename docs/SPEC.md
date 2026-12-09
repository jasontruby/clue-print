# Specification: EPD 3D Print Farm Dashboard (Stage 1)

## 1. Objective & Context
Build and deploy a live, read-only status dashboard with a searchable historical record for the EPD print farm's **29 Bambu Lab printers** (10 P1S, 8 X1E, 2 H2D, 3 H2C, 6 X2D). Runs on a dedicated Beelink mini PC and is viewable on a shop TV or local browser without Grok Bot.

Stage 1 forks `neospektra/bambu-farm-monitor` (v3.4.0, commit `255880c`) and hardens it for read-only shop deployment.

### Target installation device

The designated host is a **Beelink MINI S12 Mini PC** with an Intel 12th Gen N95, 4-core processor (up to 3.4 GHz), 8 GB DDR4 RAM, and a 480 GB SSD. The specified configuration has dual HDMI outputs for dual 4K UHD displays, Wi-Fi 5, and Bluetooth 4.2. It is marketed for home/office, HTPC, and family-NAS use; those labels do not add NAS, file-sharing, camera, or printer-control features to this project. These are designated-device specifications, not measurements of the deployed unit; confirm its exact configuration at installation.

| Area | Current project design or requirement | Designated machine | Assessment |
| --- | --- | --- | --- |
| CPU and architecture | Windows host with Docker Desktop/WSL 2; `linux/amd64` release image available. No CPU benchmark or core-count minimum is established. | Intel N95, 4 cores, up to 3.4 GHz. | Appropriate architecture for the amd64 image; CPU capacity for the full workload remains unverified. Turbo frequency is a peak, not sustained throughput. |
| Memory | Raspberry Pi guidance recommends at least 4 GB for the full farm; that is not a Windows sizing test. Docker's Windows WSL 2 requirements specify 8 GB system RAM. | 8 GB DDR4. | Meets Docker's stated memory minimum, but leaves limited headroom for Windows, WSL 2, Docker, the dashboard, and a local browser. Measure under load before acceptance; consider a compatible memory upgrade if needed. |
| Storage | Persistent history and backups are required; no Windows-host SSD capacity or endurance minimum is specified. | 480 GB SSD. | No direct capacity comparison is possible without a defined requirement; verify usable free space, endurance, and actual retention growth. Keep backups separate from the live database. |
| Display | A shop TV or browser must show the 29-printer grid at 1920x1080 without horizontal overflow. | Dual HDMI, advertised dual 4K UHD display support. | Suitable display capabilities in principle; confirm the actual TV connection, resolution, refresh rate, and kiosk rendering. A second display is optional. |
| Network | Reserved Main-network address; approved host-to-printer TCP 8883 rules and read-only MQTT. Wired Ethernet is preferred in the existing installation guidance. | Wi-Fi 5 and Bluetooth 4.2; confirm the actual wired Ethernet port and connection. | Wireless capabilities do not change firewall restrictions. Prefer the approved wired connection; Bluetooth is not required. |
| Operating system and virtualization | Dedicated Windows account, Docker Desktop with WSL 2, startup after sign-in, and no sleep/hibernate. | OS edition/build, virtualization settings, and Docker/WSL versions are not specified by the device description. | Verify a Docker-supported Windows version, WSL version, SLAT and enabled virtualization against [Docker's current requirements](https://docs.docker.com/desktop/setup/install/windows-install/) before deployment. |
| Resilience and data | Automatic recovery after power loss; persistent, bounded history and tested backups. | SSD capacity and marketed home/office use do not establish recovery or backup behavior. | Verify BIOS restore-on-power-loss, startup, free-space monitoring, and a backup/restore on the actual unit. |

The CPU, memory, storage, display, and wireless configuration above are supplied for the designated unit; the [product listing](https://www.amazon.ca/Beelink-MINI-S12-Computer-Supports/dp/B0H2LVNGSB) describes a matching configuration. Product variants may differ. The current development host's hardware has not been measured, so this comparison is against the existing project requirements, not a claim about that host.

**Deployment validation:** On the designated machine, verify the installed hardware and OS, run the existing 29-printer and 1080p kiosk checks, and observe CPU, available memory, disk space, history recording, and dashboard responsiveness over a representative operating period. Confirm startup after reboot and power recovery. The 8 GB configuration is a candidate target, not a performance guarantee.

## 2. Scope & Boundaries
* **In Scope:** Farm summary header, 29-printer status grid (online/offline, state, active job, progress, ETA, temps, AMS colors), searchable job/event history with local persistent storage and filtered spreadsheet-friendly CSV exports, optional operator-initiated CSV upload to a preconfigured Google Workspace Shared Drive, live alerts feed, security hardening, multi-subnet LAN MQTT (`192.168.1.x`, `192.168.2.x`, `192.168.6.x`), and Anthony-approved info-only P1S `pushall`.
* **Out of Scope (Stage 2):** Asana & 3D Print Database queues, weekly print-hour capacity math, automated scheduling/sync, Drive sharing-permission changes, printer control commands, and retired hardware (*Freddie Printz Jr.*).

## 3. Acceptance Criteria (Definition of Done)
- [ ] Private fork builds cleanly and passes `scripts/check_readonly_mqtt.py` (at most 1 approved P1S `pushall` call).
- [ ] `scripts/security_audit.py` confirms HTTP `403`/`404` on `/api/config/*`, `/settings.html`, `/setup.html`, `/api/status/reconnect`, `/api/status/mqtt-test/*`, and `go2rtc` `/api/*`.
- [ ] Port `1984` is unreachable from the LAN; TCP `990` remains closed in UniFi.
- [ ] Container logs and `/api/status/*` payloads contain zero access codes, serials, or `rtspx://` credential strings.
- [ ] All 24 active printers report live telemetry and the 5 down printers render offline cleanly.
- [ ] UI renders all 29 tiles cleanly at 1920x1080 on the shop TV without horizontal overflow.
- [ ] Sanitized print runs, lifecycle events, and rate-limited telemetry samples persist in a host-mounted SQLite database across container rebuilds and restarts.
- [ ] History is searchable by printer, date range, outcome/state, and job name through GET-only APIs and a dashboard History view.
- [ ] Filtered run and event exports download as spreadsheet-friendly CSV, protect text cells from formula execution, and have a documented row limit.
- [ ] An explicitly invoked host-side uploader can send only validated, sanitized history CSVs to a preconfigured Shared Drive folder; repeat pushes are idempotent snapshots, credentials stay on the host, and no sharing permissions are changed.
- [ ] Retention, consistent backup, and restore are documented and tested; the database and API contain no configured credentials, serials, IP addresses, RTSP URLs, or raw MQTT payloads.
