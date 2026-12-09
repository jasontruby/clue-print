# Clue-Print Data Structure & System Interactions

Clue-Print is designed around one core pattern: **pull read-only facts from printers and external planning sheets into one sanitized local hub, isolate durable WAL-mode SQLite stores on the persistent data volume so writers never contend, keep browser display customization strictly client-side, and isolate printer credential editing to an on-demand localhost-only wizard (`127.0.0.1:8081`) so the LAN dashboard (`:8080`) stays strictly read-only.**

---

## 1. Big-Picture Data Flow

```text
[On-Demand Localhost Setup Wizard (Path B)]
 scripts/run-setup-wizard.ps1 -> app/setup_wizard.py (127.0.0.1:8081 only)
  • Guided model-first onboarding, bulk CSV, private /24 scan, live RO MQTT test
  • Write-only secrets, ephemeral CSRF token, offline check, NTFS ACL lock, restart
                       │
                       ▼ (Writes atomically when invoked)
[Host File: config/printers.json (mounted :ro in dashboard)] <-- Secrets ONLY here + RAM
                       │
                       ▼
        ┌───────────────────────────────────┐
        │     api/status_api.py (Hub)       │ <── Inbound MQTT (TCP 8883, read-only*)
        │  Waitress on 127.0.0.1:5001       │ <── Optional Drive Print DB / Asana pollers
        │  + app/history_routes.py          │ <── Optional Camera worker (TLS/RTSPS, off)
        │  + app/farm_routes.py             │
        │  + app/admin_http.py              │
        └────────┬──────────────────┬───────┘
                 │                  │
     (Sanitized) │                  │ (Gated & sanitized, isolated SQLite stores)
                 ▼                  ▼
     ┌────────────────────┐   ┌──────────────────────────────────────────┐
     │ In-Memory Live RAM │   │  Docker Volume: clue-print_history-data  │
     │ • printer_status   │   │  • history.sqlite3 (runs/events/samples) │
     │ • _history_gate    │   │    (hourly incremental_vacuum + WAL tr.) │
     │ • 1.5s JSON+ETag   │   │  • maintenance.sqlite3 (Down/Active+log) │
     │ • maint cache      │   │  • stage2_cache.sqlite3 (Drive + Asana)  │
     │ • live JPEGs (12MB)│   │  • completion_photos.sqlite3 (JPEGs)     │
     └─────────┬──────────┘   │  • admin_password.json (scrypt hash)     │
               │              └───────────────────┬──────────────────────┘
               ▼                                  │ (Read-only SQLite / GET APIs)
     ┌────────────────────┐                       ▼
     │ nginx (port 8080)  │             ┌──────────────────────────┐
     │ 1 worker, gzip JSON│             │     External Readers     │
     │ error-only logs,   │             │ • api/mcp_server.py      │ (AI agents: alerts + SQL)
     │ blocks /config,    │             │ • scripts/upload_        │ (Manual CSV -> Drive)
     │ /setup, mutations  │             │   history_to_drive.py    │
     └─────────┬──────────┘             └──────────────────────────┘
               ▼ (ETag 304 / gzipped JSON; pauses in hidden tabs)
     ┌────────────────────┐
     │ Browser / Shop TV  │  Live tab (in-place DOM patch, 9 sort modes, drag-and-drop)
     │ + localStorage     │  Schedule tab (sync health) · History tab · Admin dialog
     └────────────────────┘
```

*\*The only outbound MQTT publish permitted in the codebase is the single approved P1S info-only `pushall` refresh in `app/mqtt_pushall.py` (enforced by `scripts/check_readonly_mqtt.py`, SEC-01).*

---

## 2. Where Data Lives (5 Layers)

### A. Private Host Config (Secrets — Never in Git, API, or DB)
- **`config/printers.json`** (mounted read-only at `/app/config/printers.json:ro` in the dashboard container and locked via `scripts/lock_config_acl.ps1` on Windows or `chmod 600` on Linux, SEC-05):
  - Stores `id`, `name`, `model`, `ip` (any private RFC1918 LAN IPv4 host: `10.x`, `172.16-31.x`, `192.168.x`), `serial`, `access_code`, and optional `location` label for each printer.
  - Loaded and validated at startup by `app/printer_config.py`; offline checks and optional private-LAN TCP/TLS probes & `/24` discovery live in `app/printer_diagnostics.py`.
  - Managed via the on-demand localhost-only Guided Setup Wizard (`app/setup_wizard.py` + `app/setup_wizard_ui.py`, launched with `scripts/run-setup-wizard.ps1` on `127.0.0.1:8081`) or direct host file edits.
  - Before data leaves `api/status_api.py` to HTTP responses, logs, or SQLite, `app/status_serializer.py` filters fields through a strict allowlist (dropping `ip`, `serial`, `access_code`, and `rtspx://` URLs), and `app/log_sanitizer.py` redacts secrets from Flask, Waitress, and MQTT loggers (SEC-02).

### B. Fast In-Memory State (RAM inside `api/status_api.py`)
- **`printer_status` dict (`api/status_api.py`):** Live telemetry merged from incoming Bambu MQTT delta reports (state, job name, progress %, remaining minutes, nozzle/bed temperatures, AMS spool slots, `last_updated`, non-sticky `hms_error`), paired with passive connection health from `app/connection_diagnostics.py`.
- **`_history_gate` dict (`api/status_api.py`):** Per-printer in-memory throttle gate that filters unchanged high-frequency MQTT packets (15–30/sec across a 29-printer fleet) before calling `_dashboard_status()` or waking the SQLite history writer—passing immediately on state/online/job/progress changes or when a sample interval is due.
- **`_status_response_cache` (`api/status_api.py`):** Short-lived (1.5s) state-fingerprinted JSON byte + `ETag` cache for `/api/status/printers` (with batched `maintenance_store.snapshot()` once per fleet request), allowing multiple polling screens to share one serialization and receive 0-byte `304 Not Modified` responses when idle.
- **`MaintenanceStore` RAM cache (`app/maintenance_store.py`):** Caches current Down/Active status in RAM and auto-reloads whenever an out-of-process CLI command modifies `maintenance.sqlite3`.
- **`SnapshotCache` (`app/snapshot_worker.py`):** When `ENABLE_CAMERA_SNAPSHOTS=true`, caches the latest normalized 640×360 live JPEG per printer in RAM only (12 MB cap, never written to disk) with ETag and age/stale metadata.

### C. Persistent SQLite Stores (`/app/data/` on `clue-print_history-data`)
Data is split across **four dedicated WAL-mode SQLite files** so background writers never block each other and `history.sqlite3` backups stay fast and compact:

1. **Live History (`/app/data/history.sqlite3` — `app/history_store.py`):**
   - `printer_state` *(1 row per printer)*: Last known state, active job, `last_sample_at`, and `active_run_id` pointer so an in-progress print resumes seamlessly across container restarts.
   - `print_runs` *(retained 365 days)*: Job start/end timestamps (UTC), outcome (`in_progress`, `completed`, `failed`, `stopped`, `interrupted`, `replaced`), and final progress.
   - `printer_events` *(retained 365 days)*: Lifecycle milestones linked to `print_runs.id`.
   - `printer_samples` *(retained 90 days)*: Rate-limited time-series snapshots (60s active / 300s idle) powering the per-run **View timeline** chart.
   - Hourly `_prune()` runs outside write transactions to delete expired rows and execute `PRAGMA incremental_vacuum(200)`, `PRAGMA wal_checkpoint(TRUNCATE)`, and `PRAGMA optimize` so disk size stays self-compacting.

2. **Internal Printer Maintenance (`/app/data/maintenance.sqlite3` — `app/maintenance_store.py`):**
   - Sole source of truth for whether a printer is marked Down or Active.
   - `printer_maintenance` *(1 row per printer)*: `is_down`, optional `reason` (≤ 160 chars), `updated_at`, `updated_by` (`web_admin` or `console`).
   - `printer_maintenance_log`: Immutable audit trail of every `marked_down` / `marked_active` change.
   - Editable via the password-protected Local Admin dialog, inline **Mark Down / Mark Active** card buttons (when signed in), and host CLI (`python3 -m app.maintenance_store set-down|set-active|list|log`).

3. **Stage 2 Planning Cache (`/app/data/stage2_cache.sqlite3` — `app/stage2_sync.py`):**
   - `print_db_catalog` *(keyed by `canonical_key`)*: Read-only mirror of the Drive Print DB spreadsheet (game, unit, plate name, estimated print hours).
   - `print_db_unmatched`: Raw Drive Print DB names that did not match the canonical naming convention.
   - `asana_plate_tasks` *(keyed by Asana `gid`)*: Read-only mirror of open Asana plate tasks (`completed_since=now`, due/gate dates, estimated hours, assigned printer, permalink).
   - Structured `api.stage2` logging + sync health exposed via `GET /api/status/sync/health` and embedded in `GET /api/schedule`.

4. **Completion Photos (`/app/data/completion_photos.sqlite3` — `app/completion_photos.py`):**
   - `print_completion_snapshots` *(keyed by `run_id`)*: Stores one 640×360 JPEG blob per completed print run when `ENABLE_CAMERA_SNAPSHOTS=true`, pruned to 30 days / latest 50 per printer. Reads recorded print-run identity read-only from `history.sqlite3` with a 5-second SQLite busy timeout.

### D. Local Admin Password Store (`/app/data/admin_password.json`)
- Managed by `app/admin_auth.py` and exposed via `app/admin_http.py` on the same persistent Docker volume.
- Stores only a salted `scrypt` password hash and a `generation` counter (no username, no plaintext password).
- Browser sessions use an `HttpOnly`, `SameSite=Strict` cookie scoped to `/api/admin` plus `X-Admin-Request: 1` CSRF protection (5 wrong attempts trigger a 60s lockout). Signing in never grants printer-control rights, cannot edit `printers.json`, and cannot bypass camera compliance checks.

### E. Browser-Local Preferences (`localStorage` — Zero Server Overhead)
- Stored privately per browser/station so wallboards and desk browsers never fight over layout or generate server writes:
  - `preferred-layout`: `auto` (Fit to screen), `4`, or `2`.
  - `preferred-sort`: `default`, `custom`, `attention`, `printing`, `finishing`, `idle`, `down`, `name`, or `model`.
  - `custom-printer-order`: Ordered array of printer IDs arranged via unified Pointer Events drag-and-drop (left-click mouse drag + 220ms touch press-and-hold; automatically reconciles added/removed printers).
  - Color scheme, sound alerts toggle, and Antigravity cursor toggle.

---

## 3. How the Systems Interact

1. **Operator → Localhost Guided Setup Wizard (Path B) → `config/printers.json`:**
   - Operator runs `scripts/run-setup-wizard.ps1`, starting an ephemeral container published strictly to `127.0.0.1:8081` with a per-launch `X-Wizard-Token` CSRF header.
   - Wizard guides model selection, private RFC1918 IP entry, optional bulk CSV import, optional `/24` TCP `8883` discovery, and bounded 5-second read-only TLS+MQTT verification (reusing `app/mqtt_pushall.py` for P1S, zero new `.publish()` calls).
   - Secrets stay write-only (never returned in `GET /api/wizard/state`). On **Finish & Apply**, the launcher runs offline `app.printer_diagnostics check`, locks Windows NTFS ACLs when `-ServiceAccount` is passed, and restarts `clue-print` so the production dashboard reloads the updated `:ro` file.
2. **Printers → Live Dashboard & History:**
   - Background TLS MQTT listeners (`TCP 8883`) update `printer_status` in RAM and pass through `_history_gate` before enqueuing sanitized snapshots to `HistoryStore`.
   - `nginx` (`worker_processes 1`, gzip for JSON/JS/CSS/SVG, error-only `access_log`, `^~` prefix protection on `/api/`) serves `www/` and proxies GET/HEAD status/farm/schedule routes plus `/api/admin/` to Waitress (`127.0.0.1:5001`).
   - `www/app.js` polls `/api/status/printers` every 5 seconds with `If-None-Match` (`304 Not Modified` when unchanged), pauses polling while `document.hidden` is true (refreshing immediately on tab focus), slows Live polling to 30s on Schedule/History tabs, patches cards in place (deferring poll DOM reorders while a card is mid-drag), and computes "Finishing within 1 hour" locally.
3. **Drive + Asana + Live MQTT + Internal Maintenance → Schedule Tab:**
   - `app/plate_matcher.py` normalizes Drive, Asana, and Bambu filenames into one deterministic `canonical_key` (`G12U1::GEAR_PLATE_02`).
   - `app/farm_routes.py` merges `is_down` from `MaintenanceStore` into configured printers before calling `app/schedule_view.py` and `app/capacity_engine.py`, excluding Down printers from rolling 7-day capacity and gate-risk buffers while surfacing Drive/Asana `sync_health`.
4. **History → Spreadsheets & AI Agents (Read-Only):**
   - `/api/status/history/export.csv` streams formula-safe CSVs (max 10,000 rows), consumed by the History tab and the manual host-side `scripts/upload_history_to_drive.py`.
   - `api/mcp_server.py` gives AI agents read-only alert states and `mode=ro` SQL `SELECT` access against `history.sqlite3` over stdin/stdout via `docker exec`.

---

## 4. Runtime Efficiency & Hardening Profile

| Control | Implementation | Purpose |
| :--- | :--- | :--- |
| **Least Privilege** | `USER clueprint` (`UID 1000`), `cap_drop: [ALL]`, `no-new-privileges:true`, `:ro` config mount | Minimizes container blast radius |
| **Resource Caps** | `mem_limit: 512m`, `pids_limit: 128`, Nginx `worker_processes 1`, Waitress `8` threads | Predictable 24/7 footprint on 8 GB Beelink / Pi |
| **Bounded Logs** | Nginx skips 2xx/3xx `access_log`, Supervisor `5MB × 2`, Docker `json-file` `10m × 3` | Prevents unattended disk-full failures |
| **Self-Healing Probe** | 60s bash `/dev/tcp` healthcheck on `127.0.0.1:8080/api/farm/summary` | Verifies Nginx + Flask/Waitress without Python cold starts |
| **SQLite Longevity** | 4 isolated WAL DBs + hourly `incremental_vacuum(200)` & `wal_checkpoint(TRUNCATE)` | Zero lock contention and bounded disk growth |
