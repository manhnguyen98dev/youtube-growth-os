# Copies the SQLite database to backend\backups\ with a UTC timestamp. Stop the backend first.
$ErrorActionPreference = "Stop"
$backend = Join-Path (Split-Path -Parent $PSScriptRoot) "backend"
$dst = Join-Path $backend "backups"; New-Item -ItemType Directory -Force $dst | Out-Null
$stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMdd-HHmmss")
Copy-Item (Join-Path $backend "data\growth_os.db") (Join-Path $dst "growth_os-$stamp.db")
Write-Host "Backup written to $dst\growth_os-$stamp.db"
# Restore: stop backend, copy a backup over backend\data\growth_os.db, start backend.
