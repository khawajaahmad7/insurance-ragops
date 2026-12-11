param(
    [int[]]$Replicas = @(1, 2, 4),
    [int]$Concurrency = 25,
    [double]$Duration = 60,
    [string]$BaseUrl = "http://localhost:8080",
    [switch]$SkipWarmup
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $repo
New-Item -ItemType Directory -Force -Path "load-testing/results" | Out-Null

if (-not $SkipWarmup) {
    Write-Host "Starting the stack..."
    docker compose up -d
    Start-Sleep -Seconds 30
}

foreach ($n in $Replicas) {
    Write-Host "=== Scaling retrieval/generation/gateway/embedding to $n replica(s) ==="
    docker compose up -d `
        --scale "retrieval=$n" `
        --scale "generation=$n" `
        --scale "gateway=$n" `
        --scale "embedding=$n"
    Start-Sleep -Seconds 25

    python load-testing/bench_replicas.py `
        --base-url $BaseUrl `
        --replicas $n `
        --concurrency $Concurrency `
        --duration $Duration `
        --output "load-testing/results/replicas_$n.json"
}

Write-Host "Restoring single-replica deployment..."
docker compose up -d --scale retrieval=1 --scale generation=1 --scale gateway=1 --scale embedding=1
Write-Host "Results are in load-testing/results/."
