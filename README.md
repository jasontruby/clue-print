# Clue-Print — Read-Only Bambu Farm Monitor

Clue-Print is a hardened, read-only status, schedule, and history dashboard for Bambu Lab 3D printer fleets. It runs in Docker (`linux/amd64`) on a Windows host (such as the dedicated **Beelink MINI S12**) or `x86_64` Linux, or directly on Windows with zero Docker using `uv` and Python.

> **Read-only by design:** The dashboard cannot start, pause, stop, or modify printer jobs or hardware settings. All printer credentials stay in a private host file (`config/printers.json`) mounted read-only into the dashboard container.

## Screenshots

Live status (simulated fleet data):

![Live printer status](docs/screenshots/live-printers.png)

Print history (SQLite history database):

![Print history](docs/screenshots/history-database.png)

Nine browser-selectable color schemes:

![Color schemes](docs/screenshots/color-schemes.png)

Read-only MCP connector tools for AI agents:

![MCP connector tools](docs/screenshots/mcp-controls.png)

---

## Quick Install on Fresh Windows 11 (Recommended)

Download and run the standalone Windows 11 bootstrap script from the **latest GitHub Release** in an **elevated PowerShell** (Run as Administrator). It installs/updates **Git**, **WSL 2 + Docker Desktop** (and/or **`uv` + Python 3.12** for zero-Docker local mode), clones `main` to `C:\clue-print`, disables AC sleep/hibernate (`OPS-04`), and runs the pre-flight check:

```powershell
Invoke-WebRequest -Uri "https://github.com/jasontruby/clue-print/releases/latest/download/bootstrap-win11.ps1" -OutFile "$env:TEMP\bootstrap-win11.ps1"
& "$env:TEMP\bootstrap-win11.ps1" -ApplyBeelinkWslCap
```

Pass `-Mode Local` for a lightweight zero-Docker install, or `-Mode Both` to set up both. *(Prefer manual steps? Continue with Section 1 below.)*

---

## 1. Prerequisites

Before starting on the Windows Beelink (or another Windows Docker host), confirm:

- You are signed in as the dedicated Windows account (`clue-print-dashboard` on the Beelink).
- **Git for Windows** and **Docker Desktop** (WSL 2 Linux engine) are installed and running.
- On the Beelink: sleep/hibernate disabled on AC power, BIOS **Restore on AC Power Loss** enabled, Windows Updates scheduled outside farm hours, and Docker Desktop configured to auto-start at sign-in.
- The host has a reserved private LAN IP address and can reach your printers on **TCP 8883** (LAN MQTT TLS). **TCP 990 (FTPS)** and **TCP 1984** must remain closed.
- You have access to your approved, restricted printer inventory (names, models, private LAN IPv4 addresses, serial numbers, and LAN access codes). Never copy real credentials into Git, chat, email, or unrestricted documents.

Verify PowerShell tools from Windows PowerShell:

```powershell
git --version
docker --version
docker compose version
wsl --status
docker info
```

> Port **8080** is for your trusted LAN only. Do not expose it to the public internet.

---

## 2. Clone & Host Pre-Flight (Windows / Beelink MINI S12)

Clone once into `C:\clue-print` (if not already present):

```powershell
Set-Location C:\
git clone https://github.com/jasontruby/clue-print.git C:\clue-print
Set-Location C:\clue-print
```

On the 8 GB **Beelink MINI S12**, apply the WSL 2 memory cap so Windows and the local 1080p shop-TV browser keep comfortable RAM headroom:

```powershell
Copy-Item .\config\beelink-mini-s12.wslconfig.example "$env:USERPROFILE\.wslconfig"
wsl --shutdown
```

Restart Docker Desktop, then run the read-only host pre-flight check (makes no changes and prints no secrets):

```powershell
.\scripts\check_beelink_preflight.ps1
```

For full Beelink launch sign-offs and soak verification, see [docs/LAUNCH_RUNBOOK.md](docs/LAUNCH_RUNBOOK.md). For an overview of Clue-Print's data structures, SQLite stores, and system interactions, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## 3. Configure Printers (Recommended: Localhost Guided Setup Wizard)

Printer credentials live strictly in a private, gitignored host file:

```text
C:\clue-print\config\printers.json
```

Docker Compose mounts this file **read-only** into the live dashboard container (`/app/config/printers.json:ro`). The production dashboard on port `8080` never serves setup pages or config write APIs (`SEC-03`, `SEC-05`).

### Option A (Recommended): Localhost-Only Guided Setup Wizard

Build (or pull) the image once, then launch the on-demand setup wizard from PowerShell in `C:\clue-print`:

```powershell
docker compose build
.\scripts\run-setup-wizard.ps1
```

What this does safely:

1. Starts an ephemeral wizard container bound **strictly to `127.0.0.1:8081`** (unreachable from the LAN, no host Python required) and opens `http://127.0.0.1:8081/` in your local browser.
2. Guides you step by step:
   - **Add a Printer:** Pick the Bambu model (`P1S`, `X1E`, `X1C`, `H2D`, `H2C`, `X2D`, or Other) for model-specific touchscreen instructions, enter Name, any **private RFC1918 LAN IPv4 address** (`10.x`, `172.16-31.x`, or `192.168.x`), optional Location/Group label, Serial Number, and LAN Access Code, then click **Test Live Connection** for a 5-second read-only TLS+MQTT check before saving.
   - **Manage / Fix Printers:** Update an IP, rotate a regenerated Access Code (stored **write-only**—never echoed back), test live connectivity, or remove example/dummy printers with one click.
   - **Bulk Import (CSV):** Paste `Name, Model, IP, Serial, AccessCode[, Location]` rows, preview validation, and import atomically.
   - **Scan a Private `/24` Subnet:** Scan any exact private `/24` (e.g. `192.168.6.0/24` or `10.42.0.0/24`) for open TCP `8883` candidates and click any result to add it.
3. When you click **Finish & Apply**, the wizard shuts down cleanly and the launcher script runs offline validation (`app.printer_diagnostics check`), optionally locks Windows NTFS permissions (pass `-ServiceAccount "clue-print-dashboard"`), and restarts `clue-print` if it is already running.

### Option B: Manual JSON Editing

To edit `config/printers.json` directly instead of using the wizard:

```powershell
Copy-Item .\config\printers.example.json .\config\printers.json
notepad .\config\printers.json
```

*(Only run `Copy-Item` the first time—it overwrites with dummy records.)*

Each record in the JSON array uses this shape:

```json
{"id": 1, "name": "Printoit", "model": "P1S", "ip": "192.168.6.101", "serial": "01P00A000000001", "access_code": "12345678", "location": "Rack A"}
```

| Field | Required | Notes |
| :--- | :--- | :--- |
| `id` | Yes | Unique positive integer (`1`, `2`, ...). No printer count cap (`MAX_PRINTERS=unlimited`). |
| `name` | Yes | Display name shown on the card. Exclude retired hardware *Freddie Printz Jr.* (`OPS-02`). |
| `model` | Yes | `P1S`, `X1E`, `X1C`, `H2D`, `H2C`, `X2D`, or other model string. |
| `ip` | Yes | Private RFC1918 LAN IPv4 host (`10.x`, `172.16-31.x`, or `192.168.x`). Replace all `192.0.2.x` placeholders. |
| `serial` | Yes | Exact printer serial number (no whitespace or `/ + #`). Replace all `DUMMY_SER_*` placeholders. |
| `access_code` | Yes | Printer's LAN access code. Replace all `DUMMY*` placeholders. |
| `location` | No | Optional display group label (defaults to the printer's subnet if omitted). |

### Validate & Lock NTFS Permissions (Windows)

Validate offline without sending network traffic or printing secrets:

```powershell
docker compose run --rm --no-deps clue-print python3 -m app.printer_diagnostics check --config /app/config/printers.json
```

Lock Windows NTFS ACLs (`SEC-05`):

```powershell
.\scripts\lock_config_acl.ps1 -ConfigPath "C:\clue-print\config\printers.json" -ServiceAccount "clue-print-dashboard"
```

---

## 4. Build, Start & Verify the Dashboard

From `C:\clue-print`:

```powershell
docker compose up -d --build
docker compose ps
```

Open the dashboard:

- On the host: `http://localhost:8080`
- From another trusted LAN device: `http://<host-ip>:8080`

Quick verification from PowerShell:

```powershell
Test-NetConnection 127.0.0.1 -Port 8080
Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/status/history/health"
```

From a second LAN machine, confirm retired/blocked surfaces stay closed:

```powershell
Test-NetConnection <host-ip> -Port 1984   # Must be False
```

And confirm `/settings.html`, `/setup.html`, `/api/config/printers`, `/api/status/reconnect`, `/api/streams`, and `/api/frame.jpeg` all return HTTP `403` or `404`.

### Immediately Change the Default Admin Password

The footer **Admin** button signs into the local password-only admin controls (default password: `password`). Change it immediately either in the Admin dialog or via console:

```powershell
docker compose exec -it clue-print python3 -m app.admin_auth change-password
```

---

## 5. Updating Printer Config, Stopping & Restarting

- **After updating `config/printers.json`** (via `.\scripts\run-setup-wizard.ps1` or Notepad + `lock_config_acl.ps1`):
  ```powershell
  docker compose restart clue-print
  ```
- **After changing `docker-compose.yml` environment variables:**
  ```powershell
  docker compose up -d
  ```
- **After pulling code updates:**
  ```powershell
  git pull origin main
  docker compose up -d --build
  ```
- **Stop without deleting data:**
  ```powershell
  docker compose down
  ```
  > Never pass `-v` (`docker compose down -v`); that deletes the `clue-print_history-data` volume containing history, maintenance tracking, and the admin password hash.

- **Inspect logs (keep private—never paste into chat or email):**
  ```powershell
  docker compose logs --tail=100 clue-print
  ```

### Migrating Legacy `C:\epd-farm-monitor` Installations

Older installs in `C:\epd-farm-monitor` stored data in `epd-farm-monitor_history-data`. Move once before pulling:

```powershell
Set-Location C:\epd-farm-monitor
docker compose down
Set-Location C:\
Move-Item C:\epd-farm-monitor C:\clue-print
Set-Location C:\clue-print
git pull
docker volume create clue-print_history-data
docker run --rm --entrypoint sh -v epd-farm-monitor_history-data:/from:ro -v clue-print_history-data:/to ghcr.io/jasontruby/clue-print:latest -c "cp -a /from/. /to/"
docker compose up -d --build
```

Verify history loads, re-run `lock_config_acl.ps1` on the new path, then remove the old volume with `docker volume rm epd-farm-monitor_history-data`.

---

## 6. Using the Dashboard Interface

### Header Controls

- **Farm summary & attention chips:** Shows online printer count, `finishing within 1 hour` summary, error/offline/paused/down chips, and a `History not recording` chip if SQLite history is degraded.
- **Freshness banner:** Updates every second; after 15 seconds without a successful refresh, cards dim and an amber banner appears with **Retry now**.
- **View tabs:** Switch between **Live status**, **Schedule**, and **History** (`ArrowLeft`, `ArrowRight`, `Home`, `End` when focused on the tab bar).
- **Sort dropdown (Live status tab, left of Card size):**
  - **Default order** (config file order)
  - **Custom order (drag)** — drag cards anywhere (excluding buttons) to arrange them into a custom layout saved locally in that browser (`localStorage` key `custom-printer-order`, zero server load). Works with mouse left-click drag (`Esc` cancels mid-drag) and phone/tablet touch (220ms press-and-hold; quick swipes still scroll normally; viewport-edge auto-scrolling moves cards across long lists). A slim bar above the grid provides a **Reset order** button.
  - **Needs attention first** (error → paused → down → offline → printing → finished → idle)
  - **Printing first** (active jobs by highest progress)
  - **Finishing soonest** (shortest remaining time first)
  - **Idle & finished first**
  - **Down first** (maintenance-flagged printers first)
  - **Name (A–Z)**
  - **Model, then name**
- **Card size (Live status tab):** **Fit to screen** (default, 6×5 target for 1080p/4K TVs), **4 per row**, or **2 per row**.

### Printer Cards & Passive Diagnostics

Each card patches in place (no snapshot flicker) and shows:

- State badge with symbol + label (`Error`, `HMS Error`, `Offline`, `Paused`, `Printing`, `Finished`, `Idle`), job name, progress bar & remaining minutes, nozzle/bed temperatures, and AMS slot chips with filament color bars.
- **Passive connection diagnostics:** Distinguishes connecting, missing/invalid serial, broker unreachable, rejected login (`rc=4/5`), rejected subscription, waiting for report (`No report`), failed P1S initial refresh, stale reports (>120s quiet), and disconnected states—without triggering browser-initiated network probes.
- **Camera preview frame (640×360):** Shows `www/assets/cursed-benchy.jpg` when `ENABLE_CAMERA_SNAPSHOTS=false` (default) or before a capture exists. When enabled (`true`), a single sequential worker captures direct TLS (P1S) or RTSPS/ffmpeg frames into bounded RAM (live) and `completion_photos.sqlite3` (one persisted completion photo per recorded run, retained 30 days / latest 50 per printer). No `go2rtc` binary exists.

### Footer Display Settings & Local Admin

All display settings save locally per browser in `localStorage` (`preferred-layout`, `preferred-sort`, `custom-printer-order`, color scheme, sound alerts, Antigravity cursor):

- **Color scheme:** Default, Adaptive (OS light/dark), Dark, Light, Tokyo Night, Colorblind-friendly Dark/Light, Solarized Dark/Light.
- **Sound alerts** (off by default): Short bell on Error/Offline/Paused; cheer on print completion. For unattended kiosks, launch Chromium with `--autoplay-policy=no-user-gesture-required`.
- **Antigravity cursor:** Optional low-CPU 30 FPS particle ring background (`www/antigravity-cursor.js`), pauses when hidden and respects reduced-motion preferences.
- **Admin button (password-only, no username):**
  - Default password is `password` (stored as a salted hash at `/app/data/admin_password.json`; 5 wrong attempts lock the web form for 60s).
  - Lets signed-in operators change the admin password and track internal printer **Down / Active** maintenance state (with optional 160-char reason notes and an audit log) in `maintenance.sqlite3`.
  - While signed in, every printer card also shows an inline **Mark Down / Mark Active** button. Marking a printer Down dims its card, displays the note, and immediately deducts its capacity from `/api/farm/summary` and `/api/schedule`.
  - Admin sign-in cannot control printers, edit `printers.json`, or bypass camera compliance checks (`SEC-04`).

### Schedule Tab (Stage 2 Read-Only)

Combines live MQTT status, internal Down/Active maintenance state, and cached Google Sheets (`Print DB`) + Asana (`completed_since=now`) plate tasks in `stage2_cache.sqlite3` to display 7-day capacity (1–14 days via API), gate risk, assigned queues, unassigned/unmatched plates, and Drive/Asana sync health. Disabled cleanly until `DRIVE_PRINT_DB_SHEET_ID` / `ASANA_PROJECT_GID` are configured.

### History Tab, Timelines & CSV Exports

Backed by `/app/data/history.sqlite3` (sanitized—never stores access codes, serials, IPs, RTSP URLs, or raw MQTT payloads):

- Filter by Printer, Print run outcome, Event state, UTC date range (`From`/`Through`), and Job name wildcard (`*`, `?`).
- Click **View timeline** on any run to inspect its progress chart (up to 500 samples) with shaded Paused/Error/Offline spans and expandable sample table.
- Click **Export print runs CSV** or **Export events CSV** to download UTF-8 BOM, Excel-formula-safe CSVs (up to 10,000 rows per export).

---

## 7. Server Efficiency & Maintenance-Free Operation

Clue-Print is tuned to run 24/7 with minimal CPU, RAM, and disk maintenance:

- **MQTT → SQLite history gate:** Unchanged high-frequency MQTT packets are filtered in memory before hitting SQLite; state/job/progress transitions record immediately, while routine samples follow `HISTORY_ACTIVE_SAMPLE_SECONDS` (60s) and `HISTORY_IDLE_SAMPLE_SECONDS` (300s).
- **Four isolated WAL-mode SQLite databases** on Docker volume `clue-print_history-data` (`/app/data/`): `history.sqlite3`, `maintenance.sqlite3`, `stage2_cache.sqlite3`, and `completion_photos.sqlite3` (no cross-feature write contention).
- **Automatic SQLite compaction & retention:** Hourly pruning deletes expired samples (default 90 days) and events/runs (default 365 days), then runs `PRAGMA incremental_vacuum(200)`, `PRAGMA wal_checkpoint(TRUNCATE)`, and `PRAGMA optimize`.
- **Low-bandwidth polling:** `/api/status/printers` batches maintenance lookups, caches responses for 1.5s across polling clients, gzips JSON/JS/CSS/SVG in Nginx, and supports `ETag` / `304 Not Modified`. Browsers pause polling when tabs are hidden (`document.hidden`) and slow Live polling to 30s while viewing Schedule or History.
- **Bounded logs & container guardrails:** Nginx runs with `worker_processes 1` and logs only 4xx/5xx responses; Supervisor caps logs at `5MB × 2`; Docker Compose sets `json-file` log rotation (`10m × 3`), `mem_limit: 512m`, `pids_limit: 128`, non-root `USER clueprint` (`UID 1000`), `cap_drop: [ALL]`, `no-new-privileges:true`, and a lightweight 60s bash `/dev/tcp` healthcheck against `/api/farm/summary`.

---

## 8. Fast Local Mode & Development (Zero-Docker / `uv`)

For rapid iteration or machines without Docker Desktop, Clue-Print runs natively on `127.0.0.1` using a lean **4-package** Python environment (`Flask`, `paho-mqtt`, `waitress`, and lazy-loaded `Pillow`) with zero Google SDK dependencies (`app/stage2_sync.py` uses pure Python stdlib for RS256 OAuth2 JWT signing and Sheets REST calls). Built-in loopback guards enforce the same `SEC-03`/`SEC-04` route blocks as Nginx.

1. **Create `.venv` and install dependencies** (takes ~1 second with `uv`):
   ```powershell
   uv venv --python 3.12 .venv
   uv pip install --python .venv\Scripts\python.exe -r api/requirements.txt pytest
   ```
2. **Run with simulated demo printers** (uses `config/printers.example.json`, stores SQLite databases in ignored `./data/`):
   ```powershell
   .\scripts\run-local.ps1 -Demo
   ```
   Open `http://127.0.0.1:8080/`.
3. **Configure real printers & run locally** (auto-uses `.venv` when Docker is absent, or pass `-Local`):
   ```powershell
   .\scripts\run-setup-wizard.ps1 -Local
   .\scripts\run-local.ps1
   ```
4. **Run static checks, Python tests, and Node UI tests:**
   ```powershell
   .venv\Scripts\python.exe scripts\check_readonly_mqtt.py
   .venv\Scripts\python.exe -m pytest tests\ -m "not e2e" -v
   node --test tests\test_printer_cards.cjs tests\test_snapshots_ui.cjs
   ```

---

## 9. Backups, Restore & Optional Google Drive Upload

### Online SQLite History Backup (WAL-Consistent + Integrity Checked)

Windows PowerShell:

```powershell
Set-Location C:\clue-print
New-Item -ItemType Directory -Force .\history-backups | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
docker compose exec -T clue-print python3 -m app.history_store backup "/app/data/backups/history-$stamp.sqlite3"
docker compose cp "clue-print:/app/data/backups/history-$stamp.sqlite3" ".\history-backups\"
```

Linux (`x86_64`):

```bash
cd ~/clue-print && mkdir -p history-backups
STAMP=$(date -u +%Y%m%d-%H%M%S)
sudo docker compose exec -T clue-print python3 -m app.history_store backup "/app/data/backups/history-$STAMP.sqlite3"
sudo docker compose cp "clue-print:/app/data/backups/history-$STAMP.sqlite3" ./history-backups/
```

### Restore a History Backup

Stop `clue-print` before atomically replacing `history.sqlite3`:

```powershell
docker compose cp ".\history-backups\history-YYYYMMDD-HHMMSS.sqlite3" "clue-print:/app/data/restore.sqlite3"
docker compose stop clue-print
docker compose run --rm --no-deps clue-print python3 -m app.history_store restore /app/data/restore.sqlite3
docker compose up -d
docker compose exec -T clue-print rm -f /app/data/restore.sqlite3
Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/status/history/health"
```

### Optional Manual Google Workspace Shared Drive CSV Upload (Host-Only)

Per `OPS-05`, CSV uploads are manual, host-only, serialized with a local lock, duplicate-protected per filter set, and never share Google credentials with the container:

```powershell
py -m venv "$env:LOCALAPPDATA\clue-print-drive-venv"
$DrivePython = "$env:LOCALAPPDATA\clue-print-drive-venv\Scripts\python.exe"
& $DrivePython -m pip install -r scripts\requirements-drive.txt
$env:GOOGLE_APPLICATION_CREDENTIALS = "$env:LOCALAPPDATA\clue-print\google-drive-service-account.json"
$env:GOOGLE_DRIVE_FOLDER_ID = "REPLACE_WITH_SHARED_DRIVE_FOLDER_ID"
& $DrivePython scripts\upload_history_to_drive.py --kind runs --printer-id 1 --from 2026-12-01 --to 2026-12-31
```

Supported flags: `--kind {runs,events}` (required), `--folder-id`, `--credentials`, `--api-url` (default `http://127.0.0.1:8080`), `--printer-id`, `--outcome` (`runs`), `--state` & `--type` (`events`), `--from`, `--to`, `--q`.

---

## 10. Operator CLI Reference

Run from `C:\clue-print` (prefix with `sudo` on Linux where needed):

- **Launch localhost Guided Setup Wizard (Windows):**
  ```powershell
  .\scripts\run-setup-wizard.ps1
  ```
- **Offline config validation (zero network I/O, zero secret output):**
  ```powershell
  docker compose run --rm --no-deps clue-print python3 -m app.printer_diagnostics check --config /app/config/printers.json
  ```
- **Optional TCP/TLS probe or `/24` private subnet discovery (CLI):**
  ```powershell
  python3 -m app.printer_diagnostics check --config .\config\printers.json --probe [--source-ip "<local-lan-ip>"] [--printer-id 1] [--timeout 2]
  python3 -m app.printer_diagnostics discover --subnet 192.168.6.0/24 [--source-ip "<local-lan-ip>"] [--timeout 2]
  ```
  Accepts any private RFC1918 IPv4 host or exact private `/24` subnet; never sends MQTT credentials.
- **Console Down/Active maintenance tracking (instant, no restart needed):**
  ```powershell
  docker compose exec -T clue-print python3 -m app.maintenance_store list
  docker compose exec -T clue-print python3 -m app.maintenance_store set-down 1 --reason "Nozzle clog"
  docker compose exec -T clue-print python3 -m app.maintenance_store set-active 1 --reason "Replaced nozzle"
  docker compose exec -T clue-print python3 -m app.maintenance_store log --limit 20
  ```
- **Console Admin password management:**
  ```powershell
  docker compose exec -it clue-print python3 -m app.admin_auth change-password
  docker compose exec -T clue-print python3 -m app.admin_auth reset-password
  ```
- **Host pre-flight & ACL lock (Windows):**
  ```powershell
  .\scripts\check_beelink_preflight.ps1
  .\scripts\lock_config_acl.ps1 -ConfigPath "C:\clue-print\config\printers.json" -ServiceAccount "clue-print-dashboard"
  ```

---

## 11. Environment Variables & API Reference

### Container Environment Variables (`docker-compose.yml`)

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `MAX_PRINTERS` | `unlimited` | Optional printer cap (`unlimited` or `0` = no cap per `OPS-01`). |
| `HISTORY_DB_PATH` | `/app/data/history.sqlite3` | Print runs, events, and telemetry samples database. |
| `MAINTENANCE_DB_PATH` | `/app/data/maintenance.sqlite3` | Internal printer Down/Active tracking & audit log database. |
| `STAGE2_DB_PATH` | `/app/data/stage2_cache.sqlite3` | Read-only Drive Print DB & Asana plate task cache. |
| `PHOTO_DB_PATH` | `/app/data/completion_photos.sqlite3` | Bounded 640×360 completion photos (when snapshots enabled). |
| `ADMIN_AUTH_PATH` | `/app/data/admin_password.json` | Salted local admin password hash (leave unset normally). |
| `HISTORY_ACTIVE_SAMPLE_SECONDS` | `60` | Routine sample interval while printing/paused (min `1`). |
| `HISTORY_IDLE_SAMPLE_SECONDS` | `300` | Routine sample interval while idle/offline (min `1`). |
| `HISTORY_SAMPLE_RETENTION_DAYS` | `90` | Days to retain detailed telemetry samples before auto-prune. |
| `HISTORY_EVENT_RETENTION_DAYS` | `365` | Days to retain events and run summaries before auto-prune. |
| `ENABLE_CAMERA_SNAPSHOTS` | `false` | `true` enables the sequential TLS/ffmpeg snapshot worker; other values fail startup. |
| `DRIVE_PRINT_DB_SHEET_ID` | *(unset)* | Optional Google Sheet ID for Stage 2 Print DB sync. |
| `DRIVE_PRINT_DB_RANGE` | `Print DB!A:Z` | Sheet tab/range for Print DB sync. |
| `GOOGLE_APPLICATION_CREDENTIALS` | *(unset)* | Optional read-only service-account JSON path for Stage 2 sync. |
| `ASANA_PROJECT_GID` | *(unset)* | Optional Asana project GID for Stage 2 read-only plate ingestion. |
| `ASANA_READ_PAT` | *(unset)* | Optional read-only Asana token (`completed_since=now`). |
| `ASANA_WRITE_PAT` / `ENABLE_ASANA_WRITES` | *(unset)* / `false` | Reserved; stays `false` unless an approved write flow is enabled. |
| `FLASK_DEBUG` / `PYTHONDONTWRITEBYTECODE` / `TZ` | `0` / `1` / `America/New_York` | Runtime hardening and container time zone. |

### Read-Only HTTP GET Endpoints (`:8080`)

- `GET /api/status/printers` — Sanitized live status list for all printers (supports `ETag` / `304 Not Modified` and gzip).
- `GET /api/status/printers/<id>` — Single printer sanitized status (or `404`).
- `GET /api/printers?group_by=model|location` — Grouped printer tiles.
- `GET /api/printers/<id>/snapshot.jpg` — Cached 640×360 JPEG with `ETag`/`304`, age, and stale headers (`404` when disabled or uncaptured).
- `GET /api/farm/summary` — Down-excluded counts + prints finishing within 1 hour.
- `GET /api/schedule?days=7` — Read-only Stage 2 schedule & capacity estimate (`days` 1–14) with `sync_health`.
- `GET /api/status/sync/health` — Drive/Asana read-only sync status.
- `GET /api/status/history/health` — History writer health & queue metrics (`503` if unavailable).
- `GET /api/status/history/runs` — Paginated runs (`printer_id`, `outcome`, `from`, `to`, `q`, `page`, `page_size`).
- `GET /api/status/history/runs/<run_id>/samples` — Up to 500 samples for one run.
- `GET /api/status/history/events` — Paginated lifecycle events (`printer_id`, `type`, `state`, `from`, `to`, `q`, `page`, `page_size`).
- `GET /api/status/history/export.csv` — Filtered UTF-8 BOM CSV (`kind=runs|events`, max 10,000 rows, `413` if exceeded).

### Local Admin Routes (`:8080`, requires `HttpOnly; SameSite=Strict` cookie + `X-Admin-Request: 1` on writes)

- `GET /api/admin/session`, `POST /api/admin/session`, `DELETE /api/admin/session`
- `POST /api/admin/password`
- `GET /api/admin/printers/maintenance`, `POST /api/admin/printers/<id>/maintenance`, `GET /api/admin/printers/maintenance/log`
- `POST /api/admin/services/camera` (validates session & boolean state, then refuses hardware execution per `SEC-04`)

---

## 12. Read-Only AI Agent Connector (MCP)

The container bundles a stdlib-only read-only Model Context Protocol server (`python3 -m api.mcp_server`) launched over stdin/stdout via `docker exec` (opens no network ports, reads only sanitized status and read-only SQLite `SELECT` queries):

- **Tools:** `get_alert_states`, `recent_alert_events`, `get_database_schema`, `query_history_database`.
- **Quick smoke test:**
  ```powershell
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}' | docker exec -i clue-print python3 -m api.mcp_server
  ```
- **MCP client configuration** (use `"servers"` in VS Code):
  ```json
  {
    "mcpServers": {
      "clue-print": {
        "command": "docker",
        "args": ["exec", "-i", "clue-print", "python3", "-m", "api.mcp_server"]
      }
    }
  }
  ```

See [docs/AGENT_TASKS.md](docs/AGENT_TASKS.md) for client setup commands and tested prompts.

---

## 13. Security Gates, Testing & Releases (Maintainers)

The container image targets `linux/amd64` exclusively (no ARM/QEMU emulation), uses a single `--no-install-recommends` runtime layer with ephemeral `python3-pip` purged after wheel installation, and bundles only **4 runtime Python packages** (`Flask`, `paho-mqtt`, `waitress`, and lazy-loaded `Pillow`; Stage 2 Google Sheets sync uses stdlib RS256/REST with zero Google SDK bloat). Three GitHub Actions gates guard `main` (see [CONSTRAINTS.md](CONSTRAINTS.md)):

1. **Gate 1 (`static-constraints`):** `python3 scripts/check_readonly_mqtt.py` (`SEC-01` — at most 1 `.publish()` in `app/mqtt_pushall.py`), `SEC-02`/`SEC-03`/`SEC-04`/`OPS-01`/`NET-01` checks, non-root `USER`, `cap_drop: [ALL]`, Waitress `127.0.0.1` bind.
2. **Gate 2 (`unit-and-integration`):**
   ```bash
   python3 -m pytest tests/ -m "not e2e" -v
   node --test tests/test_printer_cards.cjs tests/test_snapshots_ui.cjs
   ```
3. **Gate 3 (`container-audit-e2e`):** Boots hardened container with `config/printers.example.json`, verifies non-root UID, runs `python3 scripts/security_audit.py` (blocked routes, port 1984 closed, zero canary leaks across API + `docker logs` + supervisor/nginx child logs), and runs 1080p Playwright smoke test (`tests/test_ui_kiosk.py`).

### Cutting a GHCR Release (`linux/amd64`)

```bash
git fetch origin --tags
git checkout main && git pull origin main
git tag -a vX.Y.Z -m "Release vX.Y.Z"
git push origin vX.Y.Z
```

> **Docs Parity Rule:** Keep `README.md` and `Bible.txt` byte-identical whenever updating documentation.

---

## 14. Project Credit

This is a hardened fork of `neospektra/bambu-farm-monitor` by **jasontruby**. The project also credits **Anthony Buonfiglio**, **Lydia Tuttle**, **Grok bot**, and **Gemini 4 Neon**.
