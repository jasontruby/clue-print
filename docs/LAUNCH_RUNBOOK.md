# Shipping & Launch Runbook: EPD 3D Print Farm Dashboard (Stage 1)

## 1. Pre-Launch Go / No-Go Checklist
- [ ] The deployed image contains no go2rtc binary/configuration; retain ffmpeg for camera snapshots.
- [ ] Verify camera reachability after the December 5 camera/network and
  disk-photo authorization. Local .env enables capture; other deployments
  default off. Completion photos persist by recorded run ID (30 days/50 per
  printer), while live snapshots remain RAM-only.
- [ ] All 3 GitHub Actions gates (`static-constraints`, `unit-and-integration`, `container-audit-e2e`) are green on `main` and `v1.0.0` is published to private `ghcr.io`.
- [ ] Confirm inventory access restrictions and repository visibility/access. D4 camera architecture is decided, not production-verified; complete implementation/hardware acceptance before enabling capture. D5 is password-free trusted-LAN viewing; D8 selects `jasontruby/clue-print`. *(P1S `pushall` approved.)*
- [ ] Cait confirmed `Test-NetConnection <IP> -Port 8883` returned `True` on `1.x`, `2.x`, and `6.x` (TCP `990` remains closed).
- [ ] Lydia verified the six `192.168.1.x` printer IPs and *HBK HeatBreak Kid* access code.

## 2. Beelink Rollout
1. Sign into the Beelink as the dedicated dashboard account (`clue-print-dashboard`).
2. Pull the pinned release image (`v1.0.0`) from private `ghcr.io`:
   ```powershell
   $env:GHCR_PAT | docker login ghcr.io -u <github-user> --password-stdin
   docker compose pull
   ```
3. Copy `config\printers.example.json` to `config\printers.json` and populate every printer locally from the restricted inventory sheet (exclude *Freddie Printz Jr.*).
4. Lock NTFS permissions (`SEC-05`):
   ```powershell
   .\scripts\lock_config_acl.ps1 -ConfigPath "C:\clue-print\config\printers.json"
   ```
5. Boot in shadow mode:
   ```powershell
   docker compose up -d
   docker compose ps
   ```
6. From a second LAN machine, verify:
   - `/api/config/printers`, `/api/config/export`, `/settings.html`, `/setup.html`, `/api/status/reconnect`, `/api/streams` return `403`/`404`.
   - `Test-NetConnection <beelink-ip> -Port 1984` returns `False`.
   - `docker compose logs --tail=200` and `/api/status/printers` contain zero access codes, serials, or `rtspx://` credentials.
   - Every configured printer renders a tile (active printers live, down printers offline, active P1S units populate via `pushall`).
7. Launch shop TV browser at `http://<beelink-ip>:8080` in 1080p fullscreen kiosk mode and verify reboot recovery.

## 3. Rollback (< 2 Minutes)
Stopping or rolling back has zero impact on active prints.
- **Immediate stop:** `docker compose down`
- **Version rollback:** Pin previous image tag in `docker-compose.yml`, then run `docker compose pull && docker compose up -d`.
