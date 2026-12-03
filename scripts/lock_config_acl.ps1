param(
    [string]$ConfigPath = "C:\epd-farm-monitor\config\printers.json",
    [string]$ServiceAccount = "epd-dashboard"
)

if (-not (Test-Path $ConfigPath)) {
    Write-Error "Config file not found: $ConfigPath"
    exit 1
}

Write-Host "Locking NTFS permissions on $ConfigPath (SEC-05)..."
icacls $ConfigPath /inheritance:r | Out-Null
icacls $ConfigPath /grant:r "${ServiceAccount}:(R)" "NT AUTHORITY\SYSTEM:(F)" | Out-Null

Write-Host "Current ACLs:"
icacls $ConfigPath
