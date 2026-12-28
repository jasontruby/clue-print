#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Automated Windows 11 bootstrap script for Clue-Print (from main branch).

.DESCRIPTION
    Installs and updates all required software for Clue-Print on a fresh
    Windows 11 host via winget, clones or updates the GitHub repository,
    configures unattended AC power settings (OPS-04) and optional Beelink
    WSL 2 memory caps, prepares local Python (uv) when requested, and runs
    the read-only pre-flight check.

    Named bootstrap-win11.ps1 to comply with SEC-03 (scripts/install-windows.ps1
    remains disallowed by repository security gates).

.EXAMPLE
    # Full Docker Desktop setup (default, recommended for production / Beelink)
    .\bootstrap-win11.ps1 -ApplyBeelinkWslCap

.EXAMPLE
    # Lightweight zero-Docker local setup using uv + Python 3.12
    .\bootstrap-win11.ps1 -Mode Local
#>
[CmdletBinding()]
param(
    [ValidateSet("Docker", "Local", "Both")]
    [string]$Mode = "Docker",
    [string]$InstallDir = "C:\clue-print",
    [string]$RepoUrl = "https://github.com/jasontruby/clue-print.git",
    [string]$Branch = "main",
    [string]$ServiceAccount = "clue-print-dashboard",
    [switch]$ApplyBeelinkWslCap,
    [switch]$SkipPowerConfig,
    [switch]$LaunchSetupWizard
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Refresh-SessionPath {
    $machinePath = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [System.Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machinePath;$userPath"
}

function Install-OrUpdateWingetPackage {
    param(
        [Parameter(Mandatory)][string]$Id,
        [Parameter(Mandatory)][string]$DisplayName
    )
    Write-Host "Ensuring $DisplayName ($Id) is installed and up to date..." -ForegroundColor Gray
    winget list --id $Id --exact --accept-source-agreements 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) {
        winget upgrade --id $Id --exact --silent --accept-package-agreements --accept-source-agreements | Out-Host
    } else {
        winget install --id $Id --exact --silent --accept-package-agreements --accept-source-agreements | Out-Host
    }
    Refresh-SessionPath
}

Write-Host "=== Clue-Print Windows 11 Bootstrap ===" -ForegroundColor Green
Write-Host "Mode: $Mode | Target: $InstallDir | Branch: $Branch"

# 1. Verify winget is available
Write-Step "Checking winget package manager"
if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
    throw "winget is not available. Update 'App Installer' from the Microsoft Store and re-run this script."
}
winget source update | Out-Host

# 2. Install / update required software
$useDocker = $Mode -in @("Docker", "Both")
$useLocal = $Mode -in @("Local", "Both")

Write-Step "Installing / updating Git for Windows"
Install-OrUpdateWingetPackage -Id "Git.Git" -DisplayName "Git for Windows"

if ($useDocker) {
    Write-Step "Enabling WSL 2 and installing / updating Docker Desktop"
    try {
        $wslStatus = wsl --status 2>&1
        if ($LASTEXITCODE -ne 0) {
            Write-Host "Installing WSL 2 subsystem (reboot may be required afterward)..." -ForegroundColor Yellow
            wsl --install --no-distribution | Out-Host
        } else {
            Write-Host "Updating WSL 2..." -ForegroundColor Gray
            wsl --update | Out-Host
        }
    } catch {
        Write-Warning "WSL check/update returned an error: $($_.Exception.Message)"
    }
    Install-OrUpdateWingetPackage -Id "Docker.DockerDesktop" -DisplayName "Docker Desktop"
}

if ($useLocal) {
    Write-Step "Installing / updating uv (fast Python manager)"
    Install-OrUpdateWingetPackage -Id "astral-sh.uv" -DisplayName "uv"
}

# 3. Clone or update Clue-Print repository
Write-Step "Cloning / updating Clue-Print ($Branch)"
if (-not (Test-Path $InstallDir)) {
    $parentDir = Split-Path -Parent $InstallDir
    if ($parentDir -and -not (Test-Path $parentDir)) {
        New-Item -ItemType Directory -Path $parentDir -Force | Out-Null
    }
    git clone --branch $Branch $RepoUrl $InstallDir
    if ($LASTEXITCODE -ne 0) { throw "git clone failed." }
} elseif (Test-Path (Join-Path $InstallDir ".git")) {
    git -C $InstallDir fetch origin $Branch
    git -C $InstallDir checkout $Branch
    git -C $InstallDir pull --ff-only origin $Branch
    if ($LASTEXITCODE -ne 0) { throw "git pull failed." }
} else {
    throw "$InstallDir already exists and is not a git repository. Choose a different -InstallDir."
}

# 4. Prepare runtime directories
foreach ($sub in @("config", "data")) {
    $dirPath = Join-Path $InstallDir $sub
    if (-not (Test-Path $dirPath)) {
        New-Item -ItemType Directory -Path $dirPath -Force | Out-Null
    }
}

# 5. Apply optional Beelink MINI S12 WSL 2 memory cap
if ($useDocker -and $ApplyBeelinkWslCap) {
    Write-Step "Applying Beelink MINI S12 .wslconfig memory cap"
    $wslExample = Join-Path $InstallDir "config\beelink-mini-s12.wslconfig.example"
    $wslTarget = Join-Path $env:USERPROFILE ".wslconfig"
    if (Test-Path $wslExample) {
        Copy-Item -Path $wslExample -Destination $wslTarget -Force
        Write-Host "Copied $wslExample -> $wslTarget" -ForegroundColor Green
        try { wsl --shutdown | Out-Null } catch {}
    } else {
        Write-Warning "WSL config template not found at $wslExample"
    }
}

# 6. Configure unattended AC power settings (OPS-04)
if (-not $SkipPowerConfig) {
    Write-Step "Configuring unattended AC power settings (OPS-04)"
    powercfg /change standby-timeout-ac 0
    powercfg /change hibernate-timeout-ac 0
    powercfg /change monitor-timeout-ac 0
    Write-Host "Disabled AC sleep, AC hibernate, and monitor timeout." -ForegroundColor Green
}

# 7. Bootstrap Python .venv for Local mode
if ($useLocal) {
    Write-Step "Creating Python 3.12 .venv and installing dependencies via uv"
    $venvDir = Join-Path $InstallDir ".venv"
    $venvPython = Join-Path $venvDir "Scripts\python.exe"
    $reqFile = Join-Path $InstallDir "api\requirements.txt"
    Push-Location $InstallDir
    try {
        uv venv --python 3.12 $venvDir
        if ($LASTEXITCODE -ne 0) { throw "uv venv failed." }
        uv pip install --python $venvPython -r $reqFile pytest
        if ($LASTEXITCODE -ne 0) { throw "uv pip install failed." }
    } finally {
        Pop-Location
    }
    Write-Host "Local virtualenv ready at $venvDir" -ForegroundColor Green
}

# 8. Check Docker Desktop daemon (Docker mode)
if ($useDocker) {
    Write-Step "Checking Docker Desktop startup"
    $dockerExe = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
    if (Test-Path $dockerExe) {
        $regPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
        Set-ItemProperty -Path $regPath -Name "Docker Desktop" -Value "`"$dockerExe`"" -ErrorAction SilentlyContinue
        Write-Host "Configured Docker Desktop to auto-start at sign-in." -ForegroundColor Green
    }
    $dockerReady = $false
    if (Get-Command docker -ErrorAction SilentlyContinue) {
        docker info *> $null
        if ($LASTEXITCODE -eq 0) {
            $dockerReady = $true
        }
    }
    if (-not $dockerReady) {
        Write-Warning "Docker Desktop daemon is not running yet. A reboot or manual first-launch of Docker Desktop (WSL 2 engine) may be required."
    }
}

# 9. Run read-only pre-flight check (Docker mode)
$preflight = Join-Path $InstallDir "scripts\check_beelink_preflight.ps1"
if ($useDocker -and (Test-Path $preflight)) {
    Write-Step "Running read-only host pre-flight check"
    & $preflight -RepoPath $InstallDir -ExpectedAccount $ServiceAccount
}

# 10. Optional guided setup wizard launch
if ($LaunchSetupWizard) {
    $wizard = Join-Path $InstallDir "scripts\run-setup-wizard.ps1"
    if (Test-Path $wizard) {
        Write-Step "Launching Clue-Print Guided Setup Wizard"
        if ($Mode -eq "Local") {
            & $wizard -Local -ServiceAccount $ServiceAccount
        } else {
            & $wizard -ServiceAccount $ServiceAccount
        }
    }
}

Write-Host ""
Write-Host "=== Bootstrap Complete ===" -ForegroundColor Green
Write-Host "Repository: $InstallDir"
Write-Host ""
Write-Host "Next steps:" -ForegroundColor Cyan
if ($useDocker) {
    Write-Host "  1. Reboot if WSL 2 or Docker Desktop was just installed, then open Docker Desktop once."
    Write-Host "  2. Configure printers (localhost-only wizard):"
    Write-Host "       cd `"$InstallDir`"; .\scripts\run-setup-wizard.ps1 -ServiceAccount `"$ServiceAccount`""
    Write-Host "  3. Start Clue-Print:"
    Write-Host "       cd `"$InstallDir`"; docker compose up -d --build"
    Write-Host "  4. Change the default admin password (password) immediately:"
    Write-Host "       docker compose exec -it clue-print python3 -m app.admin_auth change-password"
}
if ($useLocal) {
    Write-Host "  - Local demo (zero Docker):"
    Write-Host "       cd `"$InstallDir`"; .\scripts\run-local.ps1 -Demo"
    Write-Host "  - Configure real printers locally:"
    Write-Host "       cd `"$InstallDir`"; .\scripts\run-setup-wizard.ps1 -Local"
}
Write-Host "  - Manual checks: enable BIOS 'Restore on AC Power Loss' and schedule Windows Updates outside farm hours."
