<#
.SYNOPSIS
Launch the localhost-only Clue-Print Guided Setup Wizard (Path B).

.DESCRIPTION
Runs an ephemeral, loopback-only (127.0.0.1) browser setup wizard using the
existing Clue-Print Docker image so no host Python installation is needed and
the production dashboard on port 8080 stays 100% read-only (SEC-03 / SEC-05).

When you click "Finish & Apply" in the browser, this script validates
config/printers.json offline, optionally re-locks Windows NTFS ACLs, and
restarts the clue-print dashboard container if it is running.
#>
[CmdletBinding()]
param(
    [int]$Port = 8081,
    [string]$Image = "ghcr.io/jasontruby/clue-print:latest",
    [string]$ServiceAccount = "",
    [switch]$Local,
    [switch]$NoBrowser,
    [switch]$NoRestart
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$ConfigDir = Join-Path $RepoRoot "config"
$ConfigFile = Join-Path $ConfigDir "printers.json"
$ComposeFile = Join-Path $RepoRoot "docker-compose.yml"
$AclScript = Join-Path $PSScriptRoot "lock_config_acl.ps1"
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$HasDocker = [bool](Get-Command docker -ErrorAction SilentlyContinue)
$UseLocal = $Local -or (-not $HasDocker)

if (-not (Test-Path $ConfigDir)) {
    New-Item -ItemType Directory -Path $ConfigDir | Out-Null
}

if ($UseLocal -and -not (Test-Path $VenvPython)) {
    throw "Docker is unavailable (or -Local was specified) and $VenvPython was not found. Create .venv with uv first."
}

$WizardUrl = "http://127.0.0.1:$Port/"
Write-Host ""
Write-Host "Starting Clue-Print Local Setup Wizard (localhost-only)..." -ForegroundColor Cyan
Write-Host "  Mode:   $(if ($UseLocal) { 'Local Python (.venv)' } else { 'Docker container' })"
Write-Host "  URL:    $WizardUrl"
Write-Host "  Config: $ConfigFile"
Write-Host "  Click 'Finish & Apply' in the browser (or press Ctrl+C here) when done." -ForegroundColor Gray
Write-Host ""

if (-not $NoBrowser) {
    Start-Job -ScriptBlock {
        param($url)
        Start-Sleep -Seconds 2
        Start-Process $url
    } -ArgumentList $WizardUrl | Out-Null
}

if ($UseLocal) {
    Push-Location $RepoRoot
    try {
        & $VenvPython -m app.setup_wizard --config $ConfigFile --port $Port
    } finally {
        Pop-Location
    }
} else {
    # Bind strictly to 127.0.0.1 on the host so the wizard is never exposed to the LAN.
    docker run --rm -it `
        --name clue-print-setup-wizard `
        -p "127.0.0.1:${Port}:${Port}" `
        -v "${ConfigDir}:/app/config" `
        --cap-drop=ALL `
        --security-opt=no-new-privileges:true `
        $Image `
        python3 -m app.setup_wizard --config /app/config/printers.json --port $Port --allow-docker-publish
}

Write-Host ""
if (Test-Path $ConfigFile) {
    Write-Host "Running offline configuration validation..." -ForegroundColor Cyan
    if ($UseLocal) {
        Push-Location $RepoRoot
        try {
            & $VenvPython -m app.printer_diagnostics check --config $ConfigFile
        } finally {
            Pop-Location
        }
    } else {
        docker run --rm `
            -v "${ConfigDir}:/app/config:ro" `
            --cap-drop=ALL `
            --security-opt=no-new-privileges:true `
            $Image `
            python3 -m app.printer_diagnostics check --config /app/config/printers.json
    }

    if ($ServiceAccount -and (Test-Path $AclScript)) {
        Write-Host ""
        Write-Host "Re-applying Windows NTFS ACL lock for '$ServiceAccount'..." -ForegroundColor Cyan
        & $AclScript -ConfigPath $ConfigFile -ServiceAccount $ServiceAccount
    } else {
        Write-Host ""
        Write-Host "Tip: To lock Windows NTFS permissions on config/printers.json, run:" -ForegroundColor Yellow
        Write-Host "  .\scripts\lock_config_acl.ps1 -ConfigPath `"$ConfigFile`" -ServiceAccount `"<service-account>`"" -ForegroundColor Yellow
    }

    if (-not $UseLocal -and -not $NoRestart -and (Test-Path $ComposeFile)) {
        $running = docker ps --filter "name=^/clue-print$" --format "{{.Names}}" 2>$null
        if ($running -eq "clue-print") {
            Write-Host ""
            Write-Host "Restarting clue-print dashboard container so changes take effect..." -ForegroundColor Cyan
            docker compose -f $ComposeFile restart clue-print
            Write-Host "Dashboard reloaded at http://localhost:8080/" -ForegroundColor Green
        }
    }
}
