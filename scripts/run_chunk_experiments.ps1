param(
    [int[]]$ChunkSizes = @(256, 512, 1024),
    [int[]]$Overlaps = @(0, 10, 20),
    [switch]$WithRagas
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $repo
New-Item -ItemType Directory -Force -Path "evaluation/results" | Out-Null

foreach ($chunk in $ChunkSizes) {
    foreach ($percent in $Overlaps) {
        $overlapTokens = [int][Math]::Round($chunk * $percent / 100.0)
        $tag = "chunk${chunk}_ov${percent}"

        Write-Host "=== Re-indexing with CHUNK_SIZE=$chunk CHUNK_OVERLAP=$overlapTokens ($percent%) ==="
        $env:CHUNK_SIZE = "$chunk"
        $env:CHUNK_OVERLAP = "$overlapTokens"

        docker compose up -d --force-recreate --no-deps ingestion-api ingestion-worker retrieval generation
        Start-Sleep -Seconds 20

        python scripts/seed_ingestion.py --path /data/sample --force --timeout 900

        if ($WithRagas) {
            python evaluation/run_ragas.py --tag $tag
        } else {
            python evaluation/run_ragas.py --tag $tag --no-ragas
        }
    }
}

Remove-Item Env:CHUNK_SIZE -ErrorAction SilentlyContinue
Remove-Item Env:CHUNK_OVERLAP -ErrorAction SilentlyContinue
Write-Host "Chunk-size experiments finished. See evaluation/results/."
