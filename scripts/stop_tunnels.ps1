# Stop LocalTunnel node processes started by start_tunnels.ps1.
Get-CimInstance Win32_Process |
    Where-Object { $_.Name -eq "node.exe" -and $_.CommandLine -match "localtunnel" } |
    ForEach-Object {
        Write-Output "Stopping PID $($_.ProcessId)"
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
