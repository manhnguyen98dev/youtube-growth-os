# One-time setup on Windows 11. Run from the repo root:  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Created .env from .env.example" }
if (-not (Test-Path desktop\.env.local)) { Copy-Item desktop\.env.example desktop\.env.local; Write-Host "Created desktop\.env.local" }

py -3.12 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\pip.exe install -r backend\requirements-dev.txt

Push-Location backend
& ..\.venv\Scripts\python.exe -m app.migrate
& ..\.venv\Scripts\python.exe -m pytest -q
& ..\.venv\Scripts\python.exe -m app.seed
Pop-Location

Push-Location desktop
npm ci
Pop-Location
Write-Host "Setup done. Next: scripts\run-backend.ps1 then scripts\run-desktop.ps1"
