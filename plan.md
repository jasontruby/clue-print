# EPD Print Farm Dashboard: Stage 1 and Stage 2 Plan

Updated December 4, 2026 from the attached November 24 draft and its D1-D8 decisions.

**Status:** implementation is underway in `jasontruby/clue-print`. The repository
now has live status, history, canonical plate matching, read-only ingestion,
and a Schedule view. Local preview is not proof of shop deployment, printer
reachability, successful external sync, or production acceptance.

## Goal

A live, read-only LAN status board that needs no Grok Bot account or dashboard
password. Preserve the working Flask/SQLite/vanilla-JavaScript application.
Stage 2 adds scheduling estimates without enabling printer control or automatic
Asana completion writes.

## 1. Host

- Beelink mini PC running Windows and Docker Desktop with the WSL2 backend.
  Use `restart: unless-stopped`, boot/sign-in startup, and the manual's
  sleep/power-loss protections.
- Wired LAN, reserved DHCP address, and a fixed hostname such as `printfarm-dash`.
- Shop TV kiosk and local PCs can use `http://<dashboard-host>:8080`.
- No public internet exposure, WAN forwarding, or dashboard password (D5).

## 2. Network reachability

The November 24 inventory described 29 printers:

| Subnet | Count | Models |
| --- | --- | --- |
| 192.168.6.x (Print Farm) | 10 | P1S |
| 192.168.2.x (Main) | 13 | 8 X1E, 3 H2C, 2 X2D |
| 192.168.1.x (Default) | 6 | 2 H2D, 4 X2D |

- **D1 selects Option A:** put the Beelink on Main and use least-privilege
  UniFi routing to Default and Print Farm. A Windows trunk NIC is not the plan.
- Allow TCP 8883 from the reserved Beelink address to the approved printers,
  with established/related return traffic. This is inter-VLAN routing, not
  public router port forwarding. Keep TCP 990 closed.
- Cait or Kayd is proposed to arrange the rule; confirm the responsible
  authorized network administrator before installation. Agents make no UniFi changes.
- Use inventory IPs and DHCP reservations rather than cross-VLAN discovery.
- Camera architecture is decided (D4, clarified December 4); implementation
  is in progress. Do not open TCP 322/6000 or
  change firewall rules as a side effect of updating this plan.

## 3. Read-only by design

- Subscribe to `device/<serial>/report` using LAN MQTT TLS on TCP 8883.
- **D3 permits the single P1S info-only `pushall` exception**, isolated in
  `app/mqtt_pushall.py`. The existing AST gate allows at most that one publish
  path; it does not ban every occurrence of `publish`.
- The current helper requests full P1S status on successful connection.
  Measure request frequency, response size, reconnect bursts, and host/printer
  load before introducing periodic requests. Sharing a future round-robin
  worker is an option to evaluate, not an implemented or required behavior.
- Never start, pause, stop, transfer files, or change printer settings/firmware.
  Sending print files stays manual.

## 4. Access-code handling

- **D2 selects the protected host configuration file.** In this fork it is
  `config/printers.json`, not an INI file. Follow `README.md` / `Bible.txt`
  for JSON validation, Windows NTFS ACLs, the dedicated account, and the
  read-only Docker mount.
- Copy credentials at the Beelink directly from the approved restricted source.
  Never put credentials into the plan, Git, logs, chat, email, or shared documents.
- Configuration/export/import APIs and settings/setup pages stay disabled.
  Unused go2rtc binary/configuration is removed; cameras use direct TLS/ffmpeg.
  Keep retired streaming-service port 1984 unpublished and API paths blocked.
- Repository support for protected configuration does not prove ACLs have
  been applied on the production Beelink.
- The inventory's code-column retention decision remains with the inventory owner;
  no sheet credentials are removed or moved by this documentation update.
- Keep `MAX_PRINTERS=unlimited`; the upstream 16-printer default is superseded.

## 5. Stage 1 live view and kiosk

- One status tile per configured printer: name/model, online/offline, state,
  job name, progress, remaining time, ETA, temperatures, and AMS materials.
  Grouped API data is available by model or IP-derived location; layer telemetry
  and a grouped GUI should not be treated as complete without verification.
- Farm summary and next-hour finish list; read-only Active/Down sheet sync.
  Down printers must remain visible but be excluded from active capacity.
- **D4 architecture is decided; implementation is in progress:** intermittent sequential snapshots
  with retained last images, rather than simultaneous live streams. Preserve the
  selected design. The first bounded adapters, sequential worker, RAM caches,
  read-only JPEG endpoint and tile previews exist, disabled by default.
  December 5: camera/network and disk-photo authorization confirmed.
  Capture is enabled in this local deployment via ignored .env; other
  deployments retain the default-off setting. All images are 640 x 360.
  Finished jobs show their first
  successful finished-state capture or the cursed Benchy placeholder, never
  an unrelated live frame. Completion photos persist in SQLite by recorded
  run ID, with 30-day/50-per-printer retention; live snapshots stay RAM-only.
  A missing completed-run identity uses the placeholder, not a filename guess.
  Do not mark production hardware support verified by mocks.
- History view: recent events, CSV exports, search/filter controls, and results.
- Schedule view: queues, gate risk, backlog, daily capacity, and the rolling
  next-seven-day total in printer-hours.
- Footer controls: color scheme, Sound alerts, and Antigravity cursor.
  Cursor particles are behind the cards, capped at 30 FPS/DPR 1.5, paused in
  hidden tabs, and static for reduced motion. The browser remembers the toggle.

## 6. Stage 2: schedule, backlog, and capacity

### Sources and identity

- Drive Print DB catalog, cached read-only in SQLite.
- Asana plate tasks, custom printer assignments, estimates, and gate dates,
  cached read-only with pagination.
- Live MQTT status and remaining runtime.
- Canonical production names such as `G12U1 - Gear Plate 02` produce
  `G12U1::GEAR_PLATE_02` across Drive, Asana, and Bambu filenames.
  Invalid names stay visible in the unmatched backlog.
- **D7 proposes the 3D Print Bot as naming/assignment owner**, with production
  naming guidelines, Cait having final operational say and Anthony able to
  override. The attachment explicitly asks for confirmation: treat this
  ownership hierarchy as pending, not a grant of bot write permissions.

### Scheduling rules

- Start only in staffed windows: Monday 09:30-18:00 and Tuesday-Friday
  09:30-20:00. Prints may finish overnight without staff; the next start
  waits for a staffed window and changeover.
- **D6: weekend staffing is intermittent**, not automatically staffed every
  Saturday/Sunday. The selected direction is a volunteer rotation in a shared
  Google Calendar, with staffed-date information in the GUI and capacity adjusted
  to confirmed windows. Confirm the calendar, maintainer, holiday source, event
  format/time zone, and missing/stale-data policy before implementation.
- Calendar ingestion and holiday logic are not implemented. The current engine
  still defaults to Saturday/Sunday 09:30-18:00 and an eight-hour overnight
  allowance. Current capacity is a planning estimate, not confirmed staffed hours.
- **D6 excludes Down printers automatically.** Reuse the existing Active/Down
  sheet poller and shared registry rather than requiring a camera worker.
  The engine excludes supplied Down flags; wiring the sheet-enriched status into
  the live schedule projection still needs verification/correction.
- Assigned queues sort by gate date and preserve equal-date input order.
  Stranded/unknown assignments and unmatched names remain in the backlog.
- Daily remaining hours = available printer-hours minus scheduled plate hours.
  The next-seven-day total sums the displayed daily available hours; it is not
  a calendar-week or remaining-from-this-minute guarantee.
- Gate risk is RED for a late assigned plate or a cumulative demand deficit,
  counting assigned and unassigned open work due through each gate.
- MQTT FINISH/webhooks only suggest completion. A person confirms;
  Asana writes require Anthony's approval and a separately implemented guarded
  flow. Keep `ENABLE_ASANA_WRITES=false`.

## 7. Inventory corrections and acceptance

- Historical sheet-edit work was on hold while Lydia edited it. Verify current
  inventory before declaring the November issues closed.
- Check separate Left/Main, Right, and Dual-shared build volumes.
- Derive Default/Main/Print Farm location from IP, not old spreadsheet labels.
- Recheck anomalous credential length directly at the printer without recording
  the credential here.
- Verify template-row removal and retired-printer handling against the manual.
- Verify LAN reachability, ACLs, external sync, and staffing inputs on the actual
  host. Do not equate local UI availability with shop acceptance.

## Decision register

| ID | Decision | Remaining work / boundary |
| --- | --- | --- |
| D1 | Option A: Beelink on Main, restricted inter-VLAN routing | Confirm Cait/Kayd's authorized rule owner; no WAN forwarding or agent firewall changes |
| D2 | Protected host file, following manual ACL/mount instructions | JSON in this fork, not INI; verify host permissions; inventory code retention not decided here |
| D3 | Allow only the P1S info-only pushall exception | Existing connect-time helper; measure load before considering round-robin timing |
| D4 | Architecture decided; implementation in progress | Bounded sequential capture, RAM-cached last images, read-only endpoint and tile previews; disabled by default; hardware/network acceptance still required |
| D5 | Anyone on trusted shop LAN can view, no password | Kiosk/local URL only; no public access |
| D6 | Calendar-based intermittent weekend staffing; exclude Down printers | Calendar/holiday inputs and policy pending; calendar integration missing; verify sheet-to-schedule Down propagation |
| D7 | Proposed 3D Print Bot naming/assignment; Cait final say, Anthony override | Explicit confirmation still needed; no new automation/write authorization |
| D8 | Host source at https://github.com/jasontruby/clue-print | Confirm repository visibility/access with the owner; do not infer private visibility from the URL |

## Implementation follow-through

1. Preserve existing live/history/schedule behavior and read-only constraints.
2. Complete shop-host/network/secret-handling acceptance and D3 load measurements.
3. Correct/verify sheet-to-schedule Down propagation and annotate capacity assumptions.
4. Confirm staffing calendar and D7 ownership; add read-only calendar windows,
   holiday handling, and staffed-date display with focused tests.
5. Complete D4 hardware/network acceptance behind the disabled-by-default flag.
   First-iteration modules and tile previews exist; verify supported models on
   approved hardware before production enablement.
6. Implement human-confirmed completion suggestions separately; no Asana writes
   until explicitly approved and guarded.
