@echo off
rem ================================================
rem  env-manager  (Python edition)  launcher
rem  Double-click to open. No installation needed.
rem ================================================
setlocal
cd /d "%~dp0"
set "SCRIPT=%~dp0env_manager.py"

py -3 -c "import tkinter" >nul 2>nul
if not errorlevel 1 (
    start "" pyw -3 "%SCRIPT%"
    exit /b 0
)

pythonw -c "import tkinter" >nul 2>nul
if not errorlevel 1 (
    start "" pythonw "%SCRIPT%"
    exit /b 0
)

echo.
echo  [ERROR] No Python with tkinter was found on this machine.
echo.
echo  Please install Python 3.8 or newer from:
echo      https://www.python.org/downloads/
echo  During setup, tick "Add python.exe to PATH".
echo.
pause
exit /b 1
