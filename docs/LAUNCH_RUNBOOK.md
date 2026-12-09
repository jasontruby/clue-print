# Shipping & Launch Runbook: Clue-Print Dashboard (Stage 1)

Target installation host: **Beelink MINI S12 Mini PC** (Intel 12th Gen 4-Core N95, 8 GB DDR4, 480 GB SSD, Dual HDMI). See [docs/SPEC.md](SPEC.md) for the designated hardware comparison and sizing caveats.

## 1. Pre-Launch Go / No-Go Checklist
- [ ] All 4 GitHub Actions gates (`static-constraints`, `unit-and-integration`, `container-audit-e2e`, `arm-image-build`) are green on `main`, and the target release tag (e.g., `v1.3.0` or newer) is published to `ghcr.io/jasontruby/clue-print`.
- [ ] Anthony revoked company-wide access to the Printer Inventory sheet and finalized camera (disabled by default; `go2rtc` omitted per SEC-04), viewer-auth, and repo decisions. *(P1S `pushall` approved.)*
- [ ] Cait confirmed the Beelink MINI S12 has a reserved private LAN IP, wired Ethernet is connected, and the firewall permits `TCP 8883` from the Beelink IP to your printer subnet(s) (`TCP 990` and `TCP 1984` remain closed).
- [ ] Printer inventory (names, models, private LAN IPv4 addresses, serials, and LAN access codes) is verified and up to date.

## 2. Beelink MINI S12 Host Pre-Flight (8 GB RAM / OPS-04)
Sign into the Beelink as the dedicated dashboard account (`clue-print-dashboard`) and open Windows PowerShell in `C:\clue-print`.

1. **Run the read-only host pre-flight check** (makes no system changes and never prints secrets):
   ```powershell
   .\scripts\check_beelink_preflight.ps1
   ```
   Confirm the report shows:
   - Docker-supported Windows edition/build, virtualization enabled, WSL 2 healthy, and Docker Desktop Linux engine running.
   - Wired Ethernet active on the host's reserved private LAN address (prefer Ethernet over Wi-Fi 5; Bluetooth is not needed).
   - AC sleep and hibernate timeouts set to `0` (Never).
   - Adequate free space on the 480 GB SSD for SQLite history and separate backups.

2. **Apply the 8 GB RAM WSL 2 memory cap** (prevents WSL 2 from starving Windows and the local 1080p shop-TV browser):
   ```powershell
   Copy-Item .\config\beelink-mini-s12.wslconfig.example "$env:USERPROFILE\.wslconfig"
   wsl --shutdown
   ```
   Restart Docker Desktop after `wsl --shutdown` and confirm `docker info` succeeds.

3. **Confirm manual host/BIOS settings** (cannot be verified automatically by script):
   - BIOS **Restore on AC Power Loss** is enabled.
   - Windows Update active hours / maintenance window falls outside farm hours (`Mon 9:30 AM–6:00 PM`, `Tue–Fri 9:30 AM–8:00 PM`).
   - Docker Desktop is set to start automatically when `clue-print-dashboard` signs in.

## 3. Beelink Rollout
1. Pull the pinned release image (or build locally from the pinned tag/commit):
   ```powershell
   # If the GHCR package is private, sign in first using an approved token:
   $env:GHCR_PAT | docker login ghcr.io -u <github-user> --password-stdin
   docker compose pull
   ```
2. **Configure `config\printers.json` using the localhost-only Guided Setup Wizard** (recommended — runs strictly on `127.0.0.1:8081`, tests live read-only MQTT per printer, keeps secrets write-only, excludes retired *Freddie Printz Jr.* per `OPS-02`, validates offline, and re-locks NTFS ACLs on exit):
   ```powershell
   .\scripts\run-setup-wizard.ps1 -ServiceAccount "clue-print-dashboard"
   ```
   *(Manual alternative: copy `config\printers.example.json` to `config\printers.json` on first setup, populate real private RFC1918 LAN IPv4 records from the restricted inventory sheet, then run steps 3–4 below.)*
3. **Validate the private config offline** (automatically run by the wizard; run manually after any Notepad edit — zero network traffic, zero secrets echoed):
   ```powershell
   docker compose run --rm --no-deps clue-print python3 -m app.printer_diagnostics check --config /app/config/printers.json
   ```
   Fix any reported record errors before proceeding.
4. **Lock NTFS permissions (`SEC-05`):** (automatically run when `-ServiceAccount` is passed to `run-setup-wizard.ps1`):
   ```powershell
   .\scripts\lock_config_acl.ps1 -ConfigPath "C:\clue-print\config\printers.json" -ServiceAccount "clue-print-dashboard"
   ```
   Re-run `.\scripts\check_beelink_preflight.ps1` to confirm the config JSON and ACL checks pass.
5. *(Optional, approved Beelink host only)* Run the bounded TCP/TLS reachability check on `TCP 8883` before starting the dashboard:
   ```powershell
   docker compose run --rm --no-deps clue-print python3 -m app.printer_diagnostics check --config /app/config/printers.json --probe
   ```
   *(Add `--source-ip "<beelink-lan-ip>"` if running natively on a multi-NIC host. Live MQTT login/report verification is also available per printer inside `run-setup-wizard.ps1`.)*
6. **Boot the hardened container:**
   ```powershell
   docker compose up -d
   docker compose ps
   ```
7. **Immediately change the default local admin password** (required before leaving the screen unattended; unlocks internal Down/Active maintenance tracking via the footer **Admin** dialog and inline card buttons):
   ```powershell
   docker compose exec -it clue-print python3 -m app.admin_auth change-password
   ```
   *(Or use the footer **Admin** button after signing in. Use `docker compose exec -T clue-print python3 -m app.admin_auth reset-password` only if the local admin password is lost.)*

## 4. Production Verification & 8 GB Soak Check
1. **Verify least-privilege container execution:**
   ```powershell
   docker compose exec -T clue-print id -u
   ```
   Must return non-zero (`1000` for user `clueprint`). Confirm `docker compose ps` shows the container healthy.
2. **From a second LAN machine**, verify:
   - `/api/config/printers`, `/api/config/export`, `/api/config/import`, `/api/config/bulk`, `/settings.html`, `/setup.html`, `/api/status/reconnect`, `/api/status/mqtt-test/1`, `/api/streams`, `/api/frame.jpeg`, and `/api/` return `403`/`404`/`405`.
   - `Test-NetConnection <beelink-ip> -Port 1984` returns `False`.
   - `docker compose logs --tail=200` and `/api/status/printers` contain zero access codes, serials, or `rtspx://` credentials.
   - Every configured printer renders a tile (active printers live, down printers offline cleanly, active P1S units populate via the approved `pushall` exception).
3. **Launch shop TV kiosk & observe 8 GB load:**
   - Open `http://<beelink-ip>:8080` at `1920x1080` fullscreen and verify all 29 tiles fit cleanly without horizontal overflow.
   - Observe Task Manager memory/CPU, SSD free space, `/api/status/history/health`, and dashboard responsiveness over a representative operating period; if host memory pressure is high under 8 GB DDR4, adjust `.wslconfig` or plan a RAM upgrade.
   - Test a scheduled reboot and a history backup/restore round-trip (`app.history_store backup` / `restore`) before sign-off.

## 5. Rollback (< 2 Minutes)
Stopping or rolling back has zero impact on active prints or the `clue-print_history-data` Docker volume.
- **Immediate stop:** `docker compose down` *(never pass `-v`)*
- **Version rollback:** Pin the previous image tag in `docker-compose.yml`, then run `docker compose pull && docker compose up -d`.
