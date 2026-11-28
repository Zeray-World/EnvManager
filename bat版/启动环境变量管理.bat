@echo off
rem ===== env-manager launcher =====
rem Double-click this file to open the tool. No installation needed.
setlocal
cd /d "%~dp0"
start "" powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0env-manager.ps1"
endlocal
