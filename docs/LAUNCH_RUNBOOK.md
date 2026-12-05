# Shipping & Launch Runbook: EPD 3D Print Farm Dashboard (Stage 1)

## 1. Pre-Launch Go / No-Go Checklist
- [ ] All 4 GitHub Actions gates (`static-constraints`, `unit-and-integration`, `container-audit-e2e`, `arm-image-build`) are green on `main` and `v1.1.0` is published to private `ghcr.io`.
- [ ] Anthony revoked company-wide access to the Printer Inventory sheet and finalized camera, viewer-auth, and repo decisions. *(P1S `pushall` approved.)*
- [ ] Cait confirmed `Test-NetConnection <IP> -Port 8883` returned `True` on `1.x`, `2.x`, and `6.x` (TCP `990` remains closed).
- [ ] Lydia verified the six `192.168.1.x` printer IPs and *HBK HeatBreak Kid* access code.

## 2. Beelink Rollout
1. Sign into the Beelink as the dedicated dashboard account (`clue-print-dashboard`).
2. Pull the pinned release image (`v1.1.0`) from private `ghcr.io`:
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
   - Default-off cameras: `/api/status/camera/state` returns `200` with `"enabled": false`, `/api/status/printers/11/camera/snapshot` returns `403`, `POST /api/status/camera/state` returns `403`/`405`, and `docker compose exec -T clue-print supervisorctl -c /etc/supervisor/supervisord.conf status go2rtc` reports `STOPPED`.
   - `Test-NetConnection <beelink-ip> -Port 1984` returns `False`.
   - `docker compose logs --tail=200` and `/api/status/printers` contain zero access codes, serials, or `rtspx://` credentials.
   - Every configured printer renders a tile (active printers live, down printers offline, active P1S units populate via `pushall`, and no Camera buttons appear while cameras are disabled).
7. Launch shop TV browser at `http://<beelink-ip>:8080` in 1080p fullscreen kiosk mode and verify reboot recovery.

## 3. Optional: Enabling On-Demand Cameras (`NET-03`)
Cameras ship **disabled by default** and cannot be toggled from the web UI (`SEC-03`). Only enable them after Anthony approves camera access and UniFi allows TCP `322` from the dashboard host to the printer subnets:
```powershell
docker exec clue-print python3 -m app.camera_control status
docker exec clue-print python3 -m app.camera_control enable --reason "Approved by Anthony (TCP 322 open)"
```
- The toggle persists across container restarts in `/app/data/camera_state.json` (on the `clue-print_history-data` volume) and fails closed (`OFF`) if missing or unreadable.
- On-demand Camera buttons appear only on online RTSP-capable models (`X1C`, `X1E`, `H2D`, `H2C`, `X2D`); `P1S` printers remain status-only tiles (`NET-03`).
- `go2rtc` stays bound to container `127.0.0.1:1984` behind the log-redacting wrapper `app/go2rtc_runner.py` (`SEC-02`/`SEC-04`); port `1984` remains unpublished.
- To disable cameras immediately (stops `go2rtc` and deletes `/tmp/go2rtc.runtime.yaml`):
  ```powershell
  docker exec clue-print python3 -m app.camera_control disable --reason "Disabled by operator"
  ```

## 4. Rollback (< 2 Minutes)
Stopping or rolling back has zero impact on active prints.
- **Immediate stop:** `docker compose down`
- **Version rollback:** Pin previous image tag in `docker-compose.yml`, then run `docker compose pull && docker compose up -d`.
