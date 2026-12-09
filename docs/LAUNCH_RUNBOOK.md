# Shipping & Launch Runbook: Clue-Print Dashboard (Stage 1)

Target installation host: **Beelink MINI S12 Mini PC** (Intel 12th Gen 4-Core N95, 8 GB DDR4, 480 GB SSD, Dual HDMI). See [docs/SPEC.md](SPEC.md) for the designated hardware comparison and sizing caveats.

## 1. Pre-Launch Go / No-Go Checklist
- [ ] All 4 GitHub Actions gates (`static-constraints`, `unit-and-integration`, `container-audit-e2e`, `arm-image-build`) are green on `main`, and the target release tag (e.g., `v1.1.0` or newer) is published to `ghcr.io/jasontruby/clue-print`.
- [ ] Anthony revoked company-wide access to the Printer Inventory sheet and finalized camera (disabled by default; `go2rtc` omitted per SEC-04), viewer-auth, and repo decisions. *(P1S `pushall` approved.)*
- [ ] Cait confirmed the Beelink MINI S12 has a static DHCP reservation on Main (`192.168.2.x`), wired Ethernet is connected, and UniFi permits `TCP 8883` only from the Beelink IP to `192.168.1.0/24` and `192.168.6.0/24` (`TCP 990` remains closed).
- [ ] Lydia verified the six `192.168.1.x` printer IPs and *HBK HeatBreak Kid* access code.

## 2. Beelink MINI S12 Host Pre-Flight (8 GB RAM / OPS-04)
Sign into the Beelink as the dedicated dashboard account (`clue-print-dashboard`) and open Windows PowerShell in `C:\clue-print`.

1. **Run the read-only host pre-flight check** (makes no system changes and never prints secrets):
   ```powershell
   .\scripts\check_beelink_preflight.ps1
   ```
   Confirm the report shows:
   - Docker-supported Windows edition/build, virtualization enabled, WSL 2 healthy, and Docker Desktop Linux engine running.
   - Wired Ethernet active on the reserved `192.168.2.x` Main address (prefer Ethernet over Wi-Fi 5; Bluetooth is not needed).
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
2. Copy `config\printers.example.json` to `config\printers.json` (first time only) and populate every printer locally from the restricted inventory sheet (exclude retired *Freddie Printz Jr.* per OPS-02).
3. **Validate the private config offline** (no network traffic, no secrets echoed):
   ```powershell
   docker compose run --rm --no-deps clue-print python3 -m app.printer_diagnostics check --config /app/config/printers.json
   ```
   Fix any reported record errors before proceeding.
4. **Lock NTFS permissions (`SEC-05`):**
   ```powershell
   .\scripts\lock_config_acl.ps1 -ConfigPath "C:\clue-print\config\printers.json" -ServiceAccount "clue-print-dashboard"
   ```
   Re-run `.\scripts\check_beelink_preflight.ps1` to confirm the config JSON and ACL checks pass.
5. *(Optional, approved Beelink host only)* Run the bounded TCP/TLS reachability check on `TCP 8883` before starting the dashboard:
   ```powershell
   # Replace <beelink-ip> with the reserved 192.168.2.x address:
   py -3 -m app.printer_diagnostics check --config .\config\printers.json --probe --source-ip "<beelink-ip>"
   ```
   *(If Python is not installed on the Windows host, skip directly to step 6 and use the dashboard's passive card diagnostics.)*
6. **Boot the hardened container in shadow mode:**
   ```powershell
   docker compose up -d
   docker compose ps
   ```
7. **Immediately change the default local admin password** (required before leaving the screen unattended):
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
