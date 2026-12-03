# EPD 3D Print Farm Dashboard — Stage 1 Hardened Fork

Hardened application integration for `neospektra/bambu-farm-monitor` v3.4.0, pinned to commit `255880ca6a4574886d689565b074a8ebaee54b92`.

Designed for the EPD print farm's **29 Bambu Lab printers** (10 P1S, 8 X1E, 2 H2D, 3 H2C, 6 X2D; *Freddie Printz Jr.* excluded) running read-only on a dedicated Beelink mini PC (Windows + Docker Desktop WSL 2).

## Repository Layout

```text
epd-farm-monitor/
├── .github/workflows/
│   ├── ci.yml                     # 3-gate CI (static constraints, pytest, container audit + E2E)
│   └── release.yml                # Tagged v* release publisher to private ghcr.io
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
├── CONSTRAINTS.md                 # Binding security & operational contract
├── Dockerfile                     # Pinned upstream go2rtc runtime and status API
├── docker-compose.yml             # Hardened compose (MAX_PRINTERS=32, no port 1984, ro config)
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

## Hard Rules
* Read-only on printers, UniFi, and Bambu (sole exception: info-only P1S `pushall` in `app/mqtt_pushall.py`, approved by Anthony Buonfiglio).
* Never commit `config/printers.json` or put real access codes/serials in git, logs, chat, email, or Drive docs.
* Keep TCP `990` (FTPS) closed in UniFi.
