param(
    [string]$MobileUrl = "",
    [switch]$AutoScan
)

# Runs AI Safety Guardian headless, forever: loads .env, restarts on crash, logs to logs\
$ErrorActionPreference = "Continue"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $dir

# Load settings (Telegram, passwords, ...) from .env
$envFile = Join-Path $dir ".env"
if (Test-Path $envFile) {
    Get-Content $envFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line -match '^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
            [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2].Trim().Trim('"'), "Process")
        }
    }
}

# Optional phone URL (cameras already saved in the dashboard resume on their own)
$cfgFile = Join-Path $dir "mobile_camera_url.txt"
if (-not $MobileUrl -and (Test-Path $cfgFile)) {
    $candidate = (Get-Content $cfgFile -Raw).Trim()
    if ($candidate -match '^(https?|rtsps?)://') { $MobileUrl = $candidate }
    else { Write-Host "Ignoring mobile_camera_url.txt - it does not contain a stream URL." -ForegroundColor DarkYellow }
}
if ($MobileUrl) { $env:MOBILE_CAMERA_URL = $MobileUrl }
if ($AutoScan)  { $env:AUTO_SCAN_MOBILE = "1" }
$env:PYTHONUNBUFFERED = "1"

$py = Join-Path $dir "venv\Scripts\python.exe"
$logDir = Join-Path $dir "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

while ($true) {
    $log = Join-Path $logDir ("guardian_{0}.log" -f (Get-Date -Format "yyyyMMdd"))
    ("[{0}] starting server" -f (Get-Date)) | Add-Content $log
    & $py "$dir\app.py" 2>&1 | ForEach-Object { Add-Content -Path $log -Value $_ }
    ("[{0}] server stopped (exit {1}); restarting in 10s" -f (Get-Date), $LASTEXITCODE) | Add-Content $log
    Start-Sleep -Seconds 10
}