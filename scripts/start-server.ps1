# Starts the To-Do server on 127.0.0.1 (default port 8000) from the project folder. Notes go to
# data\server.log; the server's own output to data\server-out.log (the previous run is kept as *.1).
# Used by the "Todo server" logon task, so the app is back after a reboot.
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\start-server.ps1 [-Port 8000]
# Settings (TODO_PUBLIC_URL, TODO_DB_PATH, ...) come from .env in the project folder.
param([int]$Port = 8000)

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

# Already running (for example started by hand in a terminal)? Then do nothing.
if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) {
    Add-Content -Path "data\server.log" -Encoding UTF8 -Value "$(Get-Date -Format s) port $Port already in use, not starting"
    exit 0
}

Add-Content -Path "data\server.log" -Encoding UTF8 -Value "$(Get-Date -Format s) starting on port $Port"
$out = "data\server-out.log"
if (Test-Path $out) { Move-Item $out "$out.1" -Force }
# Start-Process writes the output as plain bytes (no UTF-16 from PowerShell redirection).
$p = Start-Process -FilePath "$root\.venv\Scripts\python.exe" -WorkingDirectory $root -NoNewWindow -PassThru `
    -ArgumentList "-m", "uvicorn", "todo_server.main:app", "--host", "127.0.0.1", "--port", "$Port" `
    -RedirectStandardOutput "$out.stdout" -RedirectStandardError $out
$p.WaitForExit()
Add-Content -Path "data\server.log" -Encoding UTF8 -Value "$(Get-Date -Format s) server on port $Port stopped (exit $($p.ExitCode))"
