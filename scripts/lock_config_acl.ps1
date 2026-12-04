param(
    [string]$ConfigPath = "C:\clue-print\config\printers.json",
    [string]$ServiceAccount = "clue-print-dashboard"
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
