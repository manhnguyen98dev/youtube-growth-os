# Starts the local API on http://127.0.0.1:8765 (keep this window open).
$ErrorActionPreference = "Stop"
Set-Location (Join-Path (Split-Path -Parent $PSScriptRoot) "backend")
& ..\.venv\Scripts\python.exe -m app.migrate
& ..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8765
