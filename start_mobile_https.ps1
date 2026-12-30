$ErrorActionPreference = "Continue"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $dir

# Stop any stale Python server already listening on port 5000
$existingPids = netstat -ano | Select-String ":5000\s+.*LISTENING\s+(\d+)" | ForEach-Object {
    $_.Matches[0].Groups[1].Value
} | Select-Object -Unique
foreach ($procId in $existingPids) {
    $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($proc -and $proc.ProcessName -like "python*") {
        Write-Host "Stopping older server process (PID $procId) on port 5000..." -ForegroundColor DarkYellow
        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
    }
}

$ips = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
    Select-Object -ExpandProperty IPAddress)

$sanParts = @("DNS:localhost", "IP:127.0.0.1") + ($ips | ForEach-Object { "IP:$_" })
$sanValue = $sanParts -join ","

$cert = Join-Path $dir "cert.pem"
$key  = Join-Path $dir "key.pem"
$openssl = "C:\Program Files\Git\usr\bin\openssl.exe"
if (-not (Test-Path $openssl)) {
    $openssl = "openssl"
}
& $openssl req -x509 -newkey rsa:2048 -nodes -keyout $key -out $cert -days 365 `
    -subj "/CN=AI-Safety-Guardian" -addext "subjectAltName=$sanValue" 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Failed to generate SSL certificate with OpenSSL."
    exit 1
}

Write-Host "Starting AI Safety Guardian (HTTP + HTTPS for mobile camera)..." -ForegroundColor Cyan
Write-Host "Open on Laptop (HTTP)  : http://127.0.0.1:5000" -ForegroundColor Green
Write-Host "Open on Laptop (HTTPS) : https://localhost:5443" -ForegroundColor Green
foreach ($ip in $ips) {
    Write-Host "Open on Mobile (HTTPS) : https://${ip}:5443  (accept self-signed cert warning)" -ForegroundColor Yellow
}

& "$dir\venv\Scripts\python.exe" "$dir\app.py"
