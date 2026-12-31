@echo off
setlocal
title Tandem553
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"

if exist ".venv\ready2.txt" goto open
echo Setting up Tandem553. This only happens the first time.
echo.
echo [1/3] Checking Python...
if not exist "%PY%" (py -3 -m venv .venv 2>nul || python -m venv .venv)
if not exist "%PY%" (
  echo Python 3.10 or newer is needed: https://www.python.org/downloads/
  goto fail
)
"%PY%" --version
echo [2/3] Installing packages...
"%PY%" -m pip install --disable-pip-version-check "mcp>=1.9,<2" "pillow>=10" "uiautomation>=2.0.18" "customtkinter>=5.2"
if errorlevel 1 goto fail
echo [3/3] Checking that it can see the screen...
"%PY%" -c "import customtkinter, uiautomation, server; print(server.screen_info())"
if errorlevel 1 goto fail
echo ok> ".venv\ready2.txt"

:open
start "" ".venv\Scripts\pythonw.exe" screen.py
exit /b 0

:fail
echo.
echo Setup failed. See the message above.
pause
exit /b 1
