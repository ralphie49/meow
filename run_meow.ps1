$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $repoRoot 'venv\Scripts\python.exe'
$appDir = Join-Path $repoRoot 'meow'

if (-not (Test-Path $python)) {
    throw "Meow's virtual environment was not found at '$python'. Create it and install requirements.txt first."
}

$listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($listener) {
    throw "Port 8000 is already in use. If Meow is running in Docker Compose, stop it with 'docker compose stop' from the repository folder, then run this script again."
}

Set-Location $repoRoot
$env:MEOW_WORKSPACE_ROOT = ''
$env:MEOW_WORKSPACE_HOST_PATH = ''

Write-Host 'Starting Meow on this computer so it can access any VS Code workspace.'
Write-Host 'Keep Docker Desktop running for isolated command execution.'
& $python -m uvicorn main:app --app-dir $appDir --host 127.0.0.1 --port 8000
