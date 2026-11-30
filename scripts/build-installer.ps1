# Builds the Windows installer (.msi + NSIS .exe) into desktop\src-tauri\target\release\bundle\
$ErrorActionPreference = "Stop"
Set-Location (Join-Path (Split-Path -Parent $PSScriptRoot) "desktop")
npm run tauri build
