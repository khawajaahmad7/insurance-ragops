# Start LocalTunnel quick tunnels for the API and Grafana and print their URLs.
# Requires Node.js/npx. Quick tunnels are ephemeral; rerun after a restart.

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $repo
$logDir = Join-Path $env:TEMP "ragops-tunnels"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

function Start-Tunnel([int]$port, [string]$name) {
    $out = Join-Path $logDir "$name.out.log"
    $err = Join-Path $logDir "$name.err.log"
    Remove-Item $out, $err -ErrorAction SilentlyContinue
    Start-Process -FilePath "npx.cmd" `
        -ArgumentList "--yes", "localtunnel", "--port", "$port" `
        -RedirectStandardOutput $out -RedirectStandardError $err `
        -WindowStyle Hidden | Out-Null
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 2
        $text = (Get-Content $out -Raw -ErrorAction SilentlyContinue) + (Get-Content $err -Raw -ErrorAction SilentlyContinue)
        if ($text -match "https://[a-z0-9-]+\.loca\.lt") {
            return $Matches[0]
        }
    }
    throw "Tunnel for port $port did not produce a URL; check $err"
}

$api = Start-Tunnel 8080 "api"
$grafana = Start-Tunnel 3000 "grafana"
$password = ""
try {
    $password = (Invoke-WebRequest -Uri "https://loca.lt/mytunnelpassword" -UseBasicParsing -TimeoutSec 20).Content.Trim()
} catch {
    $password = "unavailable"
}

Write-Output "API:       $api"
Write-Output "Swagger:   $api/docs"
Write-Output "Grafana:   $grafana/d/ragops-overview"
Write-Output "Tunnel password (if prompted): $password"
Write-Output "Logs: $logDir"
