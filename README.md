# EPD 3D Print Farm Dashboard — Stage 1 Hardened Starter Overlay

Repo-ready starter overlay for the private fork of `neospektra/bambu-farm-monitor` (pinned to v3.4.0, commit `255880c`).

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
├── config/
│   └── printers.example.json      # Dummy canary config (NEVER commit config/printers.json)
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
├── docker-compose.yml             # Hardened compose (MAX_PRINTERS=32, no port 1984, ro config)
├── nginx.conf                     # Hardened reverse proxy blocking all config/mutation/go2rtc APIs
└── pytest.ini
```

## Quick Start (Local Development & Verification)

1. **Apply overlay onto upstream v3.4.0 (`255880c`):**
   ```bash
   bash scripts/init_upstream_overlay.sh
   ```
2. **Run Gate 1 (Static Security Constraints):**
   ```bash
   python3 scripts/check_readonly_mqtt.py
   ```
3. **Run Gate 2 (Unit & 29-Printer Integration Tests):**
   ```bash
   pytest tests/ -m "not e2e" -v
   ```
4. **Run Gate 3 (Container Runtime Audit & 1080p Kiosk E2E with Dummy Config):**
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
