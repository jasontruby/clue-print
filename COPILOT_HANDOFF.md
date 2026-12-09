# EPD Print Farm Dashboard — GitHub Copilot Handoff & Stage 2 Integration Plan

## December 4 Decision Update

The revised `plan.md` and README/Bible operator reference carry D1-D8 from
the attached plan. Preserve the existing Flask application; the FastAPI module
map below is a target design, not a mandate to replace the running backend.
Live/history, matching, read-only ingestion, and the combined `GET /api/schedule`
view exist. Calendar staffing and completion-write workflows remain future work.
D4 camera architecture is decided per the December 4 clarification;
implementation is in progress, not production-verified. Local preview does not establish
shop acceptance.

- **D1:** Option A, reserved Beelink address on Main and restricted inter-VLAN
  routing. Confirm the authorized Cait/Kayd rule owner; no WAN forwarding.
- **D2:** protected `config/printers.json`, not INI; follow manual ACL and
  read-only mount instructions. Do not assume production permissions or
  inventory credential-column removal are complete.
- **D3:** preserve only the approved P1S info-only `pushall` helper and AST gate.
  Measure connect/reconnect traffic before considering periodic round-robin timing.
- **D4:** architecture decided, implementation in progress: intermittent sequential snapshots
  with RAM-cached last images and age/stale display, not simultaneous streams.
  First bounded capture/cache/API/preview modules exist, disabled by default.
  All images are 640 x 360, letterboxed. A finished job with no captured completion
  image uses cursed Benchy, never a previous live image. December 5 authorization
  covers camera/network and disk completion photos. The local ignored .env
  enables capture; repository defaults remain off. Completion photos persist
  in SQLite by recorded run ID; missing run identities fail closed.
  No live capture or firewall changes are authorized by this documentation correction.
- **D5:** no dashboard password or Grok Bot account; anyone on the trusted shop
  LAN may view the kiosk URL; no public access.
- **D6:** intermittent weekend staffing via a proposed shared Google Calendar
  volunteer rotation and holiday handling. Confirm calendar ownership, event
  format/time zone, holiday source, and missing/stale-data policy first.
  Exclude Down printers using shared sheet status, independent of camera capture.
  Current fixed weekend windows are provisional; the raw-fleet schedule adapter
  needs sheet-enriched Down propagation verified/corrected.
- **D7:** proposed 3D Print Bot naming/assignment ownership, Cait final operational
  say and Anthony override; explicit confirmation is pending, not write authority.
- **D8:** source repository `https://github.com/jasontruby/clue-print`;
  owner must confirm visibility/access.

## 0. Mandatory First Step: Repository Audit (Do This Before Writing Code)
Before creating or modifying any files:
1. Inspect the current file tree, `README.md`, backend entrypoint, MQTT client, database setup, and frontend files in `jasontruby/clue-print`.
2. Compare what already exists against the **Priority Roadmap (Section 2)** and **Target Architecture (Section 3)** below.
3. Output a **Gap Analysis Table** with columns: `Priority Item | Existing File(s) in Repo | Status (Done / Partial / Missing) | Integration Notes`.
4. **Preserve working Stage 1 code.** Adapt the new modules to match existing naming conventions, frameworks, and printer registry formats rather than rewriting working code from scratch.

---

## 1. Non-Negotiable System Constraints & Guardrails
- **Host:** Mini PC on shop LAN managing **29 Bambu Lab printers** (mix of X1/X1C/X1E and P1P/P1S/A1/A1 Mini).
- **Zero-Friction Access:** LAN URL + 24/7 kiosk display. No Grok Bot account required to view.
- **Secret & Log Hygiene:**
  - **NEVER** log webhook URLs, Asana PATs, Google OAuth tokens, or Bambu RTSPS URLs / access codes in application logs, console output, or exception messages.
  - Keep read-only and write-capable Asana tokens separate (`ASANA_READ_PAT` vs. `ASANA_WRITE_PAT`).
- **Feature Kill-Switches (Safe Defaults):**
  - `ENABLE_CAMERA_SNAPSHOTS=false` by default (D4 — cameras are optional).
  - `ENABLE_ASANA_WRITES=false` by default (any Asana write requires Anthony's approval).
- **SQLite Hygiene:** Enable `PRAGMA journal_mode = WAL;` and `PRAGMA auto_vacuum = INCREMENTAL;` on startup. Never write continuous live camera frames to SSD (RAM cache or `/dev/shm` only; SQLite stores only one-time print completion photos).

---

## 2. Master Priority Roadmap (P0 → P4)

| Priority | # | Phase | Requirement | Key Details |
| :--- | :--- | :--- | :--- | :--- |
| **P0** | 1 | Stage 1A | LAN URL + Kiosk display | No Grok Bot login required |
| **P0** | 2 | Stage 1A | Core printer tiles | 1 tile/printer, grouped by model or location; name, model, online/offline, state (`idle`, `printing`, `paused`, `finished`, `failed`, `hms_error`), job/plate name, progress %, time left, ETA |
| **P0** | 3 | Stage 1A | Active / Down sheet sync | Poll Google Sheet every 5 min; grey out Down printers (3 Down today) and exclude them from active alerts/capacity |
| **P0** | 4 | Stage 1A | Farm summary + 1-hour finish list | Printing / idle / offline / error counts (excluding Down) + sorted "finishing in the next hour" list |
| **P1** | 5 | Stage 1B | Secondary tile telemetry | Layer progress, nozzle/bed temps, AMS slot colors/materials |
| **P1** | 6 | Stage 1B | Webhook & secret hygiene | Never log webhook URLs or credentials |
| **P2** | 7 | Stage 2 Prep | Plate naming convention | Deterministic canonical matcher across Drive Print DB, Asana, and Bambu MQTT filenames (`[Game][Unit] - [Plate]`) |
| **P2** | 8 | Stage 2 Prep | Read-only Drive + Asana ingestion | Sync Drive Print DB (`1xMpzxIAnTgT1Nndzn0oEucBskiwQtMr-t64t63O-d3I`) & Asana plate tasks into local SQLite cache |
| **P3** | 9 | Stage 2 Core | Printer queues + unassigned backlog | Today / Tomorrow / This Week queues per printer ordered by gate date + unassigned backlog (including plates stranded on Down printers) |
| **P3** | 10 | Stage 2 Core | Farm hours model + capacity + gate risk | Staffed start windows, overnight unattended spillover, D6 calendar-confirmed intermittent weekend/holiday staffing, Down exclusion, remaining printer-hours/day, Red/Green gate risk |
| **P4** | 11 | Stage 2B | Human-confirmed completions | MQTT `FINISH` / webhook only *suggests* completion; save 1 finish photo to DB; human confirms; Anthony approves Asana write |
| **P4** | 12 | D4 architecture decided; implementation in progress | Sequential camera snapshot waking | Bounded sequential capture, retain last RAM-cached image and age, read-only endpoint and GUI; disabled until enabled after hardware/network acceptance |

---

## 3. Target Architecture & Module Map

### Backend (FastAPI + SQLite + Lifespan)
- **`main.py` (Lifespan Manager):**
  - Startup order: `init_database()` → initial `GoogleSheetStatusSyncer.sync_once()` → `SnapshotWorker` & `CapacityEngine` on `app.state` → `paho-mqtt` (`connect_async` + `loop_start`) → optional `SnapshotWorker` thread (`daemon=False`) → `asyncio` background tasks (5-min Sheet sync, 30-min Drive Print DB sync, 5-min Asana read-only sync, 3:00 AM SQLite cleanup).
  - Shutdown order (reverse): cancel `asyncio` tasks → `worker.stop()` + `join(timeout=6.0)` → `mqtt.loop_stop()` + `disconnect()`.
- **`sheet_sync.py` (P0):** Async `httpx` + `google-auth` (`spreadsheets.readonly`) polling every 300s. Updates `sheet_status` in place (`target.update(fresh)` + prune removed keys, never `.clear()`) to avoid thread races.
- **`summary_router.py` (P0):** `GET /api/farm/summary` — excludes `Down` printers, treats MQTT heartbeats older than 120s as `offline`, returns counts + `finishing_next_hour` sorted by `remaining_minutes`.
- **`printers_router.py` (P0/P1):** `GET /api/printers?group_by=model|location` — returns all 29 tiles grouped and stably sorted by name, including layer, temps, parsed AMS hex colors, `is_down`, and `snapshot_url`.
- **`plate_matcher.py` (P2):** `normalize_plate_name(raw)` strips path prefixes, `.gcode.3mf`/`.3mf`/`.gcode`/`.stl`, and trailing `[tags]`, parses `[Game][Unit] - [Plate]`, and outputs canonical key `GAMEUNIT::PLATE_SLUG` (returns `None` on non-standard names so they surface in an unmatched list).
- **`stage2_sync.py` (P2):**
  - `DrivePrintDbSyncer`: Read-only sync from sheet `1xMpzxIAnTgT1Nndzn0oEucBskiwQtMr-t64t63O-d3I` into SQLite `print_db_catalog`.
  - `AsanaPlateSyncer`: Read-only sync of plate tasks + `"3D Print Complete"` milestone gate dates into SQLite `asana_plate_tasks`.
- **`capacity_engine.py` (P3):**
  - **Staffed start windows:** Mon `09:30–18:00`, Tue–Fri `09:30–20:00`; D6 weekend/holiday starts depend on confirmed shared-calendar staffing. Current Sat–Sun `09:30–18:00` defaults are provisional estimates, not confirmed staffing.
  - **Calendar integration (planned):** read-only shared-calendar volunteer windows, staffed-date GUI, holiday handling, and explicit missing/stale-data behavior. Do not infer staffing from the mere existence of a calendar event.
  - **Down propagation:** use sheet-enriched printer status for schedule input; the current route passes raw printer configuration and must be corrected/verified before claiming automatic sheet-based capacity exclusion.
  - **Overnight rule:** Prints start inside staffed windows and run overnight unattended; `next_valid_start()` snaps post-window finishes to the next staffed morning.
  - **Daily capacity:** `min(24.0, window_hours + expected_overnight_hours) * active_printers` minus scheduled plate hours.
  - **Red/Green gate risk:** `RED` if any assigned plate finishes past `gate_due_on` OR if cumulative farm-wide demand (assigned + unassigned) before `gate_due_on` exceeds total active printer-hours.
- **`stage2_router.py` (P3):**
  - Existing Flask implementation combines these projections in `GET /api/schedule?days=7` via `app/schedule_view.py`; preserve it rather than requiring new endpoints solely to match this module map.
  - `GET /api/schedule/queues` (buckets into `today`, `tomorrow`, `this_week`, `later`; `COALESCE(asana.est_hours, catalog.est_hours, 1.0)`).
  - `GET /api/schedule/backlog` (unassigned tasks + tasks stranded on `Down` printers + `unmatched_name` flag).
  - `GET /api/schedule/capacity?days=7`
  - `GET /api/schedule/gate-risk`
- **`completions_router.py` (P4 — Stage 2B):**
  - SQLite table `completion_approvals` with `UNIQUE(printer_id, job_key)`.
  - State machine: `suggested` → (`rejected` | `confirmed_pending_approval`) → (`asana_written` | `write_failed`).
  - Endpoints: `GET /api/completions/pending`, `POST /api/completions/{id}/confirm`, `POST /api/completions/{id}/reject`, `POST /api/completions/{id}/approve-write` (requires `ENABLE_ASANA_WRITES=true` + `ASANA_WRITE_PAT`; marks `asana_plate_tasks.completed = 1` locally on success).
- **Camera reference architecture (D4 decided; implementation in progress):**
  - Flask modules: `app/bambu_camera.py`, `app/snapshot_worker.py`,
    `app/completion_photos.py`, and read-only routes in `api/status_api.py`.
    Only one-time completion photos persist; live previews remain RAM-only.
  - Unused go2rtc image stage, binary and configuration are removed.
    Keep ffmpeg for RTSPS snapshots and retain port/API exposure protections.
  - Implemented: single sequential round-robin worker; 15-second wait between
    attempts, 32 MiB each for live and completion RAM caches, 640 x 360 normalization.
    Priority interrupts remain future work.
  - X1 series: `ffmpeg` RTSPS port 322 (`-frames:v 1`, hard 5.5s OS timeout).
  - P1/A1 series: raw TLS port 6000 (80-byte binary auth packet, 16-byte header, JPEG SOI/EOI validation, shared 4.0s monotonic deadline).
  - Port 322 is conditional under existing network constraints; port 6000 needs separate approval before a P1S adapter is enabled. D4 does not authorize firewall changes.
  - 3-failure circuit breaker (5-min cooldown).
  - Implemented: first successful finished-state capture saved to SQLite for the
    recorded run; printing/paused transitions reset preview caches. No completion
    capture means cursed Benchy, not an unrelated running/previous-job frame.
  - Implemented: `app/completion_photos.py`, one-time
    `print_completion_snapshots` storage keyed by history `run_id`.
  - `GET /api/printers/{id}/snapshot.jpg` with `ETag` (`304 Not Modified`), `X-Snapshot-Age-Seconds`, and `X-Snapshot-Stale`.
  - Implemented retention: startup, each save and at least daily; older than
    30 days OR beyond last 50 per printer, with `PRAGMA incremental_vacuum(500)`.

### Frontend (Kiosk HTML/CSS/JS)
- **`snapshots.js`:** Polls sequentially, sends `If-None-Match` ETag, decodes blobs off-screen via `img.decode()` for flicker-free swaps, revokes old `ObjectURL`s to prevent 24/7 memory leaks.
- **`completions_modal.{html,css,js}`:** Header badge polling `/api/completions/pending` every 30s; displays saved finish JPEG next to matched Asana task; wires Confirm, Reject, manual `override_asana_gid`, and Approve & Write actions.

---

## 4. Incremental Execution Plan (Execute in Order)

### PR 1 — Stage 1 Gap Closure (Only If Needed From Step 0 Audit)
- Close any missing P0/P1 items identified in the Step 0 audit (Active/Down sheet sync, 1-hour finish list, grouped tiles, secret-safe logging).

### PR 2 — Stage 2A: Plate Naming Matcher & Read-Only Ingestion
- Add `plate_matcher.py` with unit tests covering Drive, Asana, Bambu `.gcode.3mf`, en-dashes, trailing `[Rush]` tags, and invalid names.
- Add SQLite tables `print_db_catalog` and `asana_plate_tasks`.
- Add `stage2_sync.py` (`DrivePrintDbSyncer` + `AsanaPlateSyncer`) and wire into FastAPI `lifespan`.

### PR 3 — Stage 2 Core: Capacity Engine & Schedule API
- Add `capacity_engine.py` with unit tests covering:
  - Monday 6:00 PM vs. Tue–Fri 8:00 PM last-start cutoffs
  - 7:45 PM plate running overnight unattended
  - D6 calendar-confirmed weekend/holiday windows, missing/stale calendar handling, and sheet-enriched Down capacity exclusion
  - Red vs. Green gate risk (both single-printer late finish and farm-wide capacity deficit)
- Add `stage2_router.py` (`/queues`, `/backlog`, `/capacity`, `/gate-risk`) and wire into `main.py`.

### PR 4 — Stage 2B: Human-in-the-Loop Completion Confirmation
- Add `completion_approvals` and `print_completion_snapshots` tables.
- Hook MQTT `FINISH` event to create `suggested` approvals and trigger one-time finish snapshot saves.
- Add `completions_router.py` (with `ENABLE_ASANA_WRITES=false` guard) and `completions_modal.{html,css,js}`.

### PR 5 — D4 Architecture Decided: Sequential Camera Implementation
- First-iteration adapters, worker, bounded RAM caches, JPEG route and uniform
  tile previews are implemented; no production hardware acceptance is claimed.
- Keep capture disabled by default; confirm camera-port approval and verify actual supported hardware before enablement.
- Disk completion photos and bounded SQLite retention are implemented.
  Human confirmation/Asana writes and priority interrupts remain separate work.
- Measure P1S pushall load separately before considering coordination with camera timing; do not add periodic publishes as a side effect.

---

## 5. Verification Checklist (Required Before Marking Done)
- [ ] Unit tests pass for `plate_matcher.py` and `capacity_engine.py`.
- [ ] Sheet-enriched Down flags reach the schedule projection; stranded tasks stay in backlog and do not contribute available printer-hours.
- [ ] Confirm D7 naming/assignment authority before adding bot actions.
- [ ] Confirm calendar/holiday ownership and policy; test intermittent staffed dates and stale/missing inputs before presenting capacity as staffed availability.
- [ ] `ENABLE_ASANA_WRITES=false` returns `403` on `POST /api/completions/{id}/approve-write`.
- [ ] Verify disabled capture starts no worker and exposes no JPEG route; test sequential capture, timeouts, cached fallback, age/ETag, and shutdown.
- [ ] Codebase grep confirms zero logging of webhook URLs, `ASANA_*_PAT`, or `access_code`.