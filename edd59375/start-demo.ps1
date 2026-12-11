# .NET UPLIFTER - one-command local demo launcher (Windows PowerShell)
# Usage:  .\start-demo.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$env:UV_PROJECT_ENVIRONMENT = ".venv-local"
if (-not (Test-Path ".venv-local\Scripts\dotnet-migrator.exe")) {
    .\.tools\uv\uv.exe sync --extra dev --python 3.12
}
$env:DATABASE_URL = "sqlite:///./var/dev.db"
New-Item -ItemType Directory -Force var | Out-Null
.\.venv-local\Scripts\dotnet-migrator.exe init-db
Start-Process -WindowStyle Minimized .\.venv-local\Scripts\dotnet-migrator.exe -ArgumentList "worker"
Start-Process -WindowStyle Minimized .\.venv-local\Scripts\dotnet-migrator.exe -ArgumentList "serve","--port","8000"
Start-Sleep 5
Start-Process "http://localhost:8000/"
Write-Host "UPLIFTER running at http://localhost:8000/  (API docs: /docs). Stop with: Get-Process dotnet-migrator | Stop-Process"
