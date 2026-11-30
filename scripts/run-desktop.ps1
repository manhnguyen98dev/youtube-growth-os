# Opens the Tauri desktop window in dev mode (needs the backend running).
$ErrorActionPreference = "Stop"
Set-Location (Join-Path (Split-Path -Parent $PSScriptRoot) "desktop")
npm run tauri dev
