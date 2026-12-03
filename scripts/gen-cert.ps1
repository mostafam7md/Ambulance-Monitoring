# Creates the local TLS certificate for https://localhost:8443 and wss:// (Windows).
# Prefers mkcert: after `mkcert -install` the browser, Postman and the bridge all trust it.
# Falls back to an openssl local CA (from Git for Windows) that the bridge trusts but the
# browser does NOT.

$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
New-Item -ItemType Directory -Force certs | Out-Null

$Cert = 'certs\localhost.pem'
$Key  = 'certs\localhost-key.pem'
$Ca   = 'certs\ca.pem'   # the file the bridge uses as CA_FILE

function Invoke-Tool {
    param([string]$Exe, [string[]]$ToolArgs)
    $ErrorActionPreference = 'Continue'   # tools print progress on stderr; only the exit code counts
    & $Exe @ToolArgs
    if ($LASTEXITCODE -ne 0) { throw "$Exe failed with exit code $LASTEXITCODE" }
}

$mkcert = Get-Command mkcert -ErrorAction SilentlyContinue
if ($mkcert) {
    Invoke-Tool $mkcert.Source @('-install')
    Invoke-Tool $mkcert.Source @('-cert-file', $Cert, '-key-file', $Key, 'localhost', '127.0.0.1', '::1')
    $caRoot = (& $mkcert.Source -CAROOT | Out-String).Trim()
    Copy-Item (Join-Path $caRoot 'rootCA.pem') $Ca -Force
    Write-Host 'mkcert certificate ready. Browser, Postman and the bridge all trust it.' -ForegroundColor Green
}
else {
    $openssl = (Get-Command openssl -ErrorAction SilentlyContinue).Source
    if (-not $openssl) {
        $openssl = @("$env:ProgramFiles\Git\mingw64\bin\openssl.exe", "$env:ProgramFiles\Git\usr\bin\openssl.exe") |
            Where-Object { Test-Path $_ } | Select-Object -First 1
    }
    if (-not $openssl) {
        Write-Host 'Neither mkcert nor openssl was found. Install mkcert (winget install FiloSottile.mkcert) and rerun.' -ForegroundColor Red
        exit 1
    }
    Write-Host 'mkcert not found -> using an openssl local CA. The bridge trusts it, the browser does NOT.' -ForegroundColor Yellow
    Write-Host 'For browser trust: winget install FiloSottile.mkcert, open a new terminal, rerun this script.' -ForegroundColor Yellow

    if (-not (Test-Path certs\ca-key.pem)) {
        Invoke-Tool $openssl @('req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes',
            '-days', '825', '-subj', '/CN=Ambulance Backend Local CA', '-keyout', 'certs\ca-key.pem', '-out', $Ca,
            '-addext', 'basicConstraints=critical,CA:TRUE,pathlen:0',
            '-addext', 'keyUsage=critical,keyCertSign,cRLSign',
            '-addext', 'nameConstraints=critical,permitted;DNS:localhost,permitted;IP:127.0.0.0/255.0.0.0,permitted;IP:::1/ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff')
    }
    $ext = 'certs\localhost.ext'
    Set-Content -Path $ext -Encoding ascii -Value @(
        'subjectAltName=DNS:localhost,IP:127.0.0.1,IP:::1',
        'basicConstraints=critical,CA:FALSE',
        'keyUsage=critical,digitalSignature',
        'extendedKeyUsage=serverAuth')
    Invoke-Tool $openssl @('req', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes',
        '-subj', '/CN=localhost', '-keyout', $Key, '-out', 'certs\localhost.csr')
    Invoke-Tool $openssl @('x509', '-req', '-in', 'certs\localhost.csr', '-CA', $Ca, '-CAkey', 'certs\ca-key.pem',
        '-CAcreateserial', '-days', '397', '-out', $Cert, '-extfile', $ext)
    Remove-Item certs\localhost.csr, $ext -ErrorAction SilentlyContinue
    Write-Host 'openssl certificate ready.' -ForegroundColor Green
}

Write-Host "  cert: $Cert"
Write-Host "  key:  $Key"
Write-Host "  CA for the bridge (CA_FILE): $((Resolve-Path $Ca).Path)"
Write-Host 'Restart the backend and the bridge so they load the new certificate.'
