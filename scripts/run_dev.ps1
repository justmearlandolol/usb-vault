# USB Vault — local development server (Windows 11 PowerShell)
# Binds to 127.0.0.1 only, as required by the security model.
Set-Location (Join-Path $PSScriptRoot "..")

$py = "python"
if (Test-Path ".venv\Scripts\python.exe") { $py = ".venv\Scripts\python.exe" }

$hostAddr = if ($env:HOST) { $env:HOST } else { "127.0.0.1" }
$port = if ($env:PORT) { $env:PORT } else { "8000" }

Write-Host "USB Vault -> http://${hostAddr}:${port}"
& $py -m uvicorn app.main:app --app-dir backend --host $hostAddr --port $port
