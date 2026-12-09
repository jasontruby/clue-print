<#
.SYNOPSIS
    Read-only host pre-flight check for deploying Clue-Print on the Beelink MINI S12.
.DESCRIPTION
    Inspects Windows OS, CPU/RAM/disk headroom, WSL 2 / .wslconfig memory cap,
    Docker Desktop availability, AC sleep/hibernate settings (OPS-04), network
    interfaces (NET-02), and config/printers.json JSON & NTFS ACL state (SEC-05).

    This script is strictly read-only: it never modifies Windows settings, files,
    firewall rules, or Docker state, and never prints printer credentials.
#>
[CmdletBinding()]
param(
    [string]$RepoPath = "",
    [string]$ConfigPath = "",
    [string]$ExpectedAccount = "clue-print-dashboard",
    [string]$ExpectedMainPrefix = "192.168.2."
)

$ErrorActionPreference = "Continue"

if ([string]::IsNullOrWhiteSpace($RepoPath)) {
    $RepoPath = Split-Path -Parent $PSScriptRoot
}
if ([string]::IsNullOrWhiteSpace($ConfigPath)) {
    $ConfigPath = Join-Path $RepoPath "config\printers.json"
}

$passCount = 0
$warnCount = 0
$failCount = 0

function Write-Check {
    param(
        [ValidateSet("PASS", "WARN", "FAIL", "INFO")]
        [string]$Status,
        [string]$Area,
        [string]$Message
    )
    switch ($Status) {
        "PASS" { $script:passCount++ }
        "WARN" { $script:warnCount++ }
        "FAIL" { $script:failCount++ }
    }
    Write-Output ("[{0,-4}] {1,-16} {2}" -f $Status, $Area, $Message)
}

Write-Output "=== Clue-Print Beelink MINI S12 Read-Only Pre-Flight ==="
Write-Output ("Timestamp (UTC): " + (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ"))
Write-Output ""

# 1. Account & OS
$currentUser = $env:USERNAME
if ($currentUser -ieq $ExpectedAccount) {
    Write-Check "PASS" "Account" "Signed in as dedicated account '$currentUser'."
} else {
    Write-Check "WARN" "Account" "Signed in as '$currentUser' (runbook expects dedicated account '$ExpectedAccount')."
}

try {
    $os = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop
    $cs = Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction Stop
    $cpu = Get-CimInstance -ClassName Win32_Processor -ErrorAction Stop | Select-Object -First 1
    $ramGB = [math]::Round(($cs.TotalPhysicalMemory / 1GB), 2)
    Write-Check "INFO" "OS" "$($os.Caption) (Build $($os.BuildNumber), $($os.OSArchitecture))"
    Write-Check "INFO" "Hardware" "$($cs.Manufacturer) $($cs.Model) | CPU: $($cpu.Name) ($($cpu.NumberOfCores) cores) | RAM: ${ramGB} GB"
    if ($ramGB -lt 7.5) {
        Write-Check "FAIL" "Memory" "Detected ${ramGB} GB RAM; Docker Desktop on Windows requires at least 8 GB."
    } elseif ($ramGB -le 9.0) {
        Write-Check "WARN" "Memory" "Detected ${ramGB} GB RAM (8 GB class); apply .wslconfig memory cap and measure under load."
    } else {
        Write-Check "PASS" "Memory" "Detected ${ramGB} GB RAM."
    }
    if ($cpu.VirtualizationFirmwareEnabled -eq $true -or $cs.HypervisorPresent -eq $true) {
        Write-Check "PASS" "Virtualization" "Hardware virtualization / hypervisor is active."
    } else {
        Write-Check "WARN" "Virtualization" "Could not confirm virtualization firmware enabled; verify BIOS virtualization and SLAT."
    }
} catch {
    Write-Check "WARN" "Hardware" "Unable to query CIM hardware details ($($_.Exception.GetType().Name))."
}

# 2. Disk Space
try {
    $driveLetter = (Split-Path -Qualifier $RepoPath).TrimEnd(":")
    $driveInfo = New-Object System.IO.DriveInfo($driveLetter)
    if (-not $driveInfo.IsReady) {
        Write-Check "WARN" "Storage" "Drive ${driveLetter}: is not ready for free-space inspection."
    } else {
        $freeGB = [math]::Round(($driveInfo.AvailableFreeSpace / 1GB), 1)
        $totalGB = [math]::Round(($driveInfo.TotalSize / 1GB), 1)
        if ($freeGB -lt 20) {
            Write-Check "FAIL" "Storage" "Drive ${driveLetter}: has only ${freeGB} GB free of ${totalGB} GB (< 20 GB minimum headroom)."
        } elseif ($freeGB -lt 50) {
            Write-Check "WARN" "Storage" "Drive ${driveLetter}: has ${freeGB} GB free of ${totalGB} GB; monitor SQLite history and backup growth."
        } else {
            Write-Check "PASS" "Storage" "Drive ${driveLetter}: has ${freeGB} GB free of ${totalGB} GB."
        }
    }
} catch {
    Write-Check "WARN" "Storage" "Unable to inspect free disk space for $RepoPath ($($_.Exception.GetType().Name))."
}

# 3. Required Tools & Docker Engine
foreach ($cmd in @("git", "docker", "wsl")) {
    $found = Get-Command $cmd -ErrorAction SilentlyContinue
    if ($found) {
        Write-Check "PASS" "Tool:$cmd" "Found at $($found.Source)"
    } else {
        Write-Check "FAIL" "Tool:$cmd" "Required tool '$cmd' not found in PATH."
    }
}

$dockerInfoOut = & docker info --format "{{.OSType}}/{{.Architecture}} (Server {{.ServerVersion}})" 2>&1
if ($LASTEXITCODE -eq 0) {
    Write-Check "PASS" "DockerEngine" "Connected: $($dockerInfoOut -join ' ')"
} else {
    Write-Check "FAIL" "DockerEngine" "Docker daemon unreachable; ensure Docker Desktop (WSL 2 engine) is running."
}

# 4. WSL 2 Memory Cap (.wslconfig)
$wslConfigPath = Join-Path $env:USERPROFILE ".wslconfig"
if (Test-Path $wslConfigPath) {
    $wslRaw = Get-Content $wslConfigPath -Raw -ErrorAction SilentlyContinue
    if ($wslRaw -match '(?im)^\s*memory\s*=\s*(\S+)') {
        Write-Check "PASS" "WSLConfig" "Found $wslConfigPath with memory=$($Matches[1])."
    } else {
        Write-Check "WARN" "WSLConfig" "Found $wslConfigPath, but no explicit 'memory=' cap is set (see config\beelink-mini-s12.wslconfig.example)."
    }
} else {
    Write-Check "WARN" "WSLConfig" "No $wslConfigPath found; recommended on 8 GB Beelink MINI S12 (copy config\beelink-mini-s12.wslconfig.example)."
}

# 5. Power & Resilience (OPS-04)
try {
    $sleepOut = (& powercfg /query SCHEME_CURRENT SUB_SLEEP STANDBYIDLE 2>&1) -join "`n"
    $hiberOut = (& powercfg /query SCHEME_CURRENT SUB_SLEEP HIBERNATEIDLE 2>&1) -join "`n"
    $acSleep = if ($sleepOut -match 'Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)') { [Convert]::ToInt32($Matches[1], 16) } else { -1 }
    $acHiber = if ($hiberOut -match 'Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)') { [Convert]::ToInt32($Matches[1], 16) } else { -1 }
    if ($acSleep -eq 0 -and $acHiber -eq 0) {
        Write-Check "PASS" "Power(OPS-04)" "AC sleep (0s) and AC hibernate (0s) are disabled."
    } elseif ($acSleep -lt 0 -and $acHiber -lt 0) {
        Write-Check "WARN" "Power(OPS-04)" "Could not parse powercfg AC sleep/hibernate settings; verify manually."
    } else {
        Write-Check "FAIL" "Power(OPS-04)" "AC sleep=${acSleep}s, hibernate=${acHiber}s (both must be 0 / Never per OPS-04)."
    }
} catch {
    Write-Check "WARN" "Power(OPS-04)" "Unable to query powercfg settings."
}
Write-Check "INFO" "ManualChecks" "Confirm BIOS 'Restore on AC power loss' is enabled and Windows Updates are outside farm hours (Mon 9:30-18:00, Tue-Fri 9:30-20:00)."

# 6. Network Interfaces (NET-02)
try {
    $adapters = Get-NetAdapter -ErrorAction Stop | Where-Object { $_.Status -eq "Up" }
    $wiredUp = @($adapters | Where-Object { $_.Name -match 'Ethernet' -or $_.InterfaceDescription -match 'Ethernet|Realtek|Intel.*Network' })
    $ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' }
    $mainIps = @($ips | Where-Object { $_.IPAddress.StartsWith($ExpectedMainPrefix) })

    if ($wiredUp.Count -gt 0) {
        Write-Check "PASS" "Network(LAN)" "Wired Ethernet adapter up: $(($wiredUp | Select-Object -ExpandProperty Name) -join ', ')."
    } else {
        Write-Check "WARN" "Network(LAN)" "No wired Ethernet adapter appears Up; wired Ethernet is preferred over Wi-Fi."
    }

    if ($mainIps.Count -gt 0) {
        Write-Check "PASS" "Network(Main)" "Active IPv4 in ${ExpectedMainPrefix}x detected: $(($mainIps | Select-Object -ExpandProperty IPAddress) -join ', '). Confirm DHCP reservation + UniFi TCP 8883 rules."
    } else {
        Write-Check "WARN" "Network(Main)" "No active IPv4 starting with '$ExpectedMainPrefix' found. Verify Main-network static DHCP reservation (NET-02)."
    }
} catch {
    Write-Check "WARN" "Network" "Unable to query NetAdapter/NetIPAddress ($($_.Exception.GetType().Name))."
}

# 7. Private Printer Config & NTFS ACLs (SEC-05)
if (Test-Path $ConfigPath) {
    try {
        $parsed = Get-Content -Path $ConfigPath -Raw -ErrorAction Stop | ConvertFrom-Json
        $count = @($parsed).Count
        if ($count -gt 0) {
            Write-Check "PASS" "Config(JSON)" "Valid JSON syntax at $ConfigPath ($count record(s); contents not displayed)."
        } else {
            Write-Check "FAIL" "Config(JSON)" "$ConfigPath parsed as empty; populate real printer records before launch."
        }
    } catch {
        Write-Check "FAIL" "Config(JSON)" "$ConfigPath is unreadable or invalid JSON."
    }

    try {
        $acl = Get-Acl -Path $ConfigPath -ErrorAction Stop
        $broadPrincipals = @($acl.Access | Where-Object {
            $_.IdentityReference.Value -match '^(Everyone|BUILTIN\\Users|NT AUTHORITY\\Authenticated Users)$'
        })
        if (-not $acl.AreAccessRulesProtected) {
            Write-Check "FAIL" "Config(SEC-05)" "NTFS inheritance is still enabled on $ConfigPath. Run .\scripts\lock_config_acl.ps1."
        } elseif ($broadPrincipals.Count -gt 0) {
            Write-Check "FAIL" "Config(SEC-05)" "Broad Windows group has access to $ConfigPath. Run .\scripts\lock_config_acl.ps1."
        } else {
            Write-Check "PASS" "Config(SEC-05)" "NTFS inheritance is disabled and no broad user groups have access."
        }
    } catch {
        Write-Check "WARN" "Config(SEC-05)" "Unable to inspect NTFS ACLs on $ConfigPath."
    }
} else {
    Write-Check "WARN" "Config(SEC-05)" "$ConfigPath does not exist yet. Copy config\printers.example.json, edit locally, then run .\scripts\lock_config_acl.ps1."
}

Write-Output ""
Write-Output ("Summary: {0} PASS, {1} WARN, {2} FAIL" -f $passCount, $warnCount, $failCount)
if ($failCount -gt 0) {
    exit 1
}
exit 0
