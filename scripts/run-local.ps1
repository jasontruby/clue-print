<#
.SYNOPSIS
Run Clue-Print directly on Windows without Docker using the local uv virtualenv.

.DESCRIPTION
Serves the read-only Clue-Print dashboard and API strictly on 127.0.0.1:<Port>
with the same SEC-03/SEC-04 route blocks enforced by Nginx in container mode.
#>
[CmdletBinding()]
param(
    [int]$Port = 8080,
    [switch]$Demo,
    [string]$ConfigPath = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$VenvDir = Join-Path $RepoRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$DataDir = Join-Path $RepoRoot "data"

if (-not (Test-Path $VenvPython)) {
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        throw "Local virtualenv missing and 'uv' is not installed. Create .venv and install api/requirements.txt first."
    }
    Write-Host "Bootstrapping local Python environment with uv..." -ForegroundColor Cyan
    & uv venv --python 3.12 $VenvDir
    & uv pip install --python $VenvPython -r (Join-Path $RepoRoot "api\requirements.txt") pytest
}

if ($ConfigPath) {
    $ResolvedConfig = (Resolve-Path $ConfigPath).Path
} elseif ($Demo) {
    $ResolvedConfig = Join-Path $RepoRoot "config\printers.example.json"
} else {
    $DefaultConfig = Join-Path $RepoRoot "config\printers.json"
    if (-not (Test-Path $DefaultConfig)) {
        throw "Missing config\printers.json. Run with -Demo for simulated data, or run .\scripts\run-setup-wizard.ps1 -Local to configure real printers."
    }
    $ResolvedConfig = $DefaultConfig
}

if (-not (Test-Path $DataDir)) {
    New-Item -ItemType Directory -Path $DataDir | Out-Null
}

$env:PRINTERS_CONFIG_PATH = $ResolvedConfig
$env:CLUE_PRINT_PORT = "$Port"
$env:CLUE_PRINT_SERVE_WEB = "1"
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:HISTORY_DB_PATH = Join-Path $DataDir "history.sqlite3"
$env:MAINTENANCE_DB_PATH = Join-Path $DataDir "maintenance.sqlite3"
$env:STAGE2_DB_PATH = Join-Path $DataDir "stage2_cache.sqlite3"
$env:PHOTO_DB_PATH = Join-Path $DataDir "completion_photos.sqlite3"
$env:ADMIN_AUTH_PATH = Join-Path $DataDir "admin_password.json"
if (-not $env:ENABLE_CAMERA_SNAPSHOTS) {
    $env:ENABLE_CAMERA_SNAPSHOTS = "false"
}
if (-not $env:MAX_PRINTERS) {
    $env:MAX_PRINTERS = "unlimited"
}

Write-Host ""
Write-Host "Starting Clue-Print locally (zero-Docker, loopback-only)..." -ForegroundColor Cyan
Write-Host "  URL:    http://127.0.0.1:$Port/"
Write-Host "  Config: $ResolvedConfig"
Write-Host "  Data:   $DataDir"
Write-Host "  Press Ctrl+C to stop." -ForegroundColor Gray
Write-Host ""

Push-Location $RepoRoot
try {
    & $VenvPython -m api.status_api
} finally {
    Pop-Location
}
