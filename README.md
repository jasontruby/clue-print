# EPD 3D Print Farm Dashboard — Stage 1 Hardened Fork

Hardened application integration for `neospektra/bambu-farm-monitor` v3.4.0, pinned to commit `255880ca6a4574886d689565b074a8ebaee54b92`.

Designed for the EPD print farm's **29 Bambu Lab printers** (10 P1S, 8 X1E, 2 H2D, 3 H2C, 6 X2D; *Freddie Printz Jr.* excluded) running read-only on a dedicated Beelink mini PC (Windows + Docker Desktop WSL 2).

See [Bible.txt](Bible.txt) for step-by-step Windows and Raspberry Pi setup, printer configuration, and image rebuild instructions. Tagged releases publish `linux/amd64`, `linux/arm64`, and `linux/arm/v7` variants.

## Repository Layout

```text
epd-farm-monitor/
├── .github/workflows/
│   ├── ci.yml                     # 4-gate CI, including ARM64 and ARMv7 image builds
│   └── release.yml                # Tagged v* multi-architecture publisher to private ghcr.io
├── app/
│   ├── __init__.py
│   ├── log_sanitizer.py           # SEC-02 global log redaction filter
│   ├── mqtt_pushall.py            # SEC-01 isolated P1S pushall helper (approved by Anthony)
│   └── status_serializer.py       # SEC-02 strict allowlist serializer for /api/status/*
├── api/
│   └── status_api.py              # Read-only MQTT status collector and sanitized API
├── config/
│   └── printers.example.json      # Dummy canary config (NEVER commit config/printers.json)
├── www/
│   ├── app.js                     # Read-only status dashboard
│   ├── index.html
│   └── style.css
├── docs/
│   ├── SPEC.md                    # Stage 1 specification
│   ├── TASKS.md                   # Phase 0–3 task breakdown
│   └── LAUNCH_RUNBOOK.md          # Beelink rollout, verification matrix, and rollback runbook
├── scripts/
│   ├── check_readonly_mqtt.py     # SEC-01 AST build gate
│   ├── init_upstream_overlay.sh   # Clone upstream 255880c & strip forbidden files
│   ├── lock_config_acl.ps1        # SEC-05 Windows NTFS ACL lockdown for Beelink
│   └── security_audit.py          # SEC-02/03/04 runtime audit against localhost:8080
├── tests/
│   ├── __init__.py
│   ├── conftest.py                # 29-printer synthetic farm fixture (24 active, 5 down)
│   ├── test_farm_scale.py         # Integration tests (OPS-01, OPS-02, OPS-03)
│   ├── test_security_units.py     # Unit tests (SEC-01, SEC-02)
│   └── test_ui_kiosk.py           # Playwright 1080p shop TV E2E smoke test
├── .gitignore
├── Bible.txt                     # Plain-language Windows installation and operator manual
├── CONSTRAINTS.md                 # Binding security & operational contract
├── Dockerfile                     # Pinned upstream go2rtc runtime and status API
├── docker-compose.yml             # Hardened multi-architecture compose (MAX_PRINTERS=32, no port 1984)
├── nginx.conf                     # Hardened reverse proxy blocking all config/mutation/go2rtc APIs
├── supervisord.conf               # nginx, status API, and loopback-only go2rtc
└── pytest.ini
```

## Quick Start (Local Development & Verification)

1. **Run Gate 1 (Static Security Constraints):**
   ```bash
   python3 scripts/check_readonly_mqtt.py
   ```
2. **Run Gate 2 (Unit & 29-Printer Integration Tests):**
   ```bash
   pytest tests/ -m "not e2e" -v
   ```
3. **For local container verification, prepare a local-only dummy config and run Gate 3 (runtime audit and 1080p kiosk E2E):**
   ```bash
   cp config/printers.example.json config/printers.json
   docker compose up -d --build
   python3 scripts/security_audit.py
   pytest tests/test_ui_kiosk.py -m e2e -v
   docker compose down -v && rm -f config/printers.json
   ```

## Setup (Printer Configuration)

Printer IP addresses, serial numbers, and access codes belong in a private `config/printers.json` file on the Beelink (the Docker host). Put it in the `config` folder next to `docker-compose.yml`. The file stays outside the Docker image. This Compose entry connects the host file to the container:

```yaml
- ./config/printers.json:/app/config/printers.json:ro
```

The path before the colon is the file on the Beelink, relative to `docker-compose.yml`; the path after the colon is where the API reads it inside the container. `ro` means read-only. Do not copy real printer details into the image, `config/printers.example.json`, or any tracked file.

### Create and edit the file on the Beelink

1. Sign in to the Beelink as the dedicated `epd-dashboard` account and open PowerShell. These commands assume the project is installed at `C:\epd-farm-monitor`; if yours is elsewhere, substitute that path. Run the first-setup commands in order:
   ```powershell
   Set-Location C:\epd-farm-monitor
   Copy-Item .\config\printers.example.json .\config\printers.json
   notepad .\config\printers.json
   ```
   Edit `printers.json`, not `printers.example.json`. The example has 29 canary entries; replace the dummy entries with the details for the 29 printers in the intended fleet (excluding *Freddie Printz Jr.*). Save and close Notepad, then validate the JSON:
   ```powershell
   Get-Content .\config\printers.json -Raw | ConvertFrom-Json | Out-Null
   if ($?) { Write-Host "JSON syntax is valid." }
   ```
   If `ConvertFrom-Json` reports an error, stop, fix the file, and rerun the validation command. Only after it succeeds, lock the file permissions and start the dashboard:
   ```powershell
   .\scripts\lock_config_acl.ps1 -ConfigPath "C:\epd-farm-monitor\config\printers.json"
   docker compose up -d
   docker compose ps
   ```
   The ACL command assumes the dedicated Windows account and default path described in the launch runbook.
2. The file is JSON: it starts with `[` and ends with `]`, making a list of printer objects. Each printer object is enclosed in `{ }`. For example, this is one complete object copied from the canary file:
   ```json
   {"id": 1, "name": "Mock-P1S-01", "model": "P1S", "ip": "192.0.2.101", "serial": "DUMMY_SER_000001", "access_code": "DUMMY001"}
   ```
   Those are **dummy values only**. In your private file, replace the name with a recognizable printer label; replace the model with the printer's model; replace `192.0.2.101` with its actual LAN IP address; replace `DUMMY_SER_000001` with the printer's serial number; and replace `DUMMY001` with its access code. Keep the field names, double quotes, and braces as shown. Assign each printer its own object and a unique numeric `id` (for example, 1 through 29). Separate objects with commas. Do not add comments or a comma after the last object; JSON does not allow either.
3. Keep the entire `printers.json` file on the Beelink at `<project folder>\config\printers.json`. The `192.0.2.x` addresses, `DUMMY_SER_...` serials, and `DUMMY...` access codes in the example are placeholders and will not connect to your printers. The real config is Git-ignored, but still keep it private and do not commit, email, or paste it into chat.
4. To change the configuration later, open PowerShell and run:
   ```powershell
   Set-Location C:\epd-farm-monitor
   notepad .\config\printers.json
   ```
   Edit the file, save it, and close Notepad. Validate the JSON first:
   ```powershell
   Get-Content .\config\printers.json -Raw | ConvertFrom-Json | Out-Null
   if ($?) { Write-Host "JSON syntax is valid." }
   ```
   If validation succeeds, reapply the file permissions and restart the dashboard:
   ```powershell
   .\scripts\lock_config_acl.ps1 -ConfigPath "C:\epd-farm-monitor\config\printers.json"
   docker compose restart bambu-farm-monitor
   ```
   Do not include Markdown code fences in the file; `printers.json` must contain only the JSON list. Do not rerun `Copy-Item` after first setup, because it would replace your real printer entries with the canary values. The config is mounted read-only in the container; editing the host file does not modify or rebuild the image.

## Hard Rules
* Read-only on printers, UniFi, and Bambu (sole exception: info-only P1S `pushall` in `app/mqtt_pushall.py`, approved by Anthony Buonfiglio).
* Never commit `config/printers.json` or put real access codes/serials in git, logs, chat, email, or Drive docs.
* Keep TCP `990` (FTPS) closed in UniFi.

## Credits

This project is a hardened fork of [neospektra's Bambu Farm Monitor](https://github.com/neospektra/bambu-farm-monitor), based on commit `255880ca6a4574886d689565b074a8ebaee54b92`.

Thanks to contributors Anthony Buonfiglio, Lydia Tuttle, Grok bot, and Gemini 4 Neon.
