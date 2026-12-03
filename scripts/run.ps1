# Runs the API over HTTPS, bound to 127.0.0.1 only (Windows).
#   scripts\run.ps1              https://localhost:8443
#   scripts\run.ps1 -Port 9443   another port
param([int]$Port = 8443)

$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')

if (-not (Test-Path certs\localhost.pem) -or -not (Test-Path certs\localhost-key.pem)) {
    Write-Host 'No certificate. Run scripts\gen-cert.ps1 first.' -ForegroundColor Red
    exit 1
}
if (-not (Test-Path .venv\Scripts\uvicorn.exe)) {
    Write-Host 'No virtual environment. See docs\Getting-Started-Windows.pdf (step 3).' -ForegroundColor Red
    exit 1
}

# uvicorn logs to stderr; with 'Stop', Windows PowerShell 5.1 would treat that as an error.
$ErrorActionPreference = 'Continue'
# Clients only listen on the WebSocket, so cap what they can send at 64 KB.
& .\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port $Port `
    --ssl-keyfile certs\localhost-key.pem --ssl-certfile certs\localhost.pem `
    --ws-max-size 65536 @args
exit $LASTEXITCODE
