@echo off
setlocal EnableExtensions EnableDelayedExpansion

cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Python virtual environment not found at .venv\Scripts\python.exe
    echo Create the virtual environment and install dependencies first.
    exit /b 1
)

if exist ".env" (
    echo Loading environment variables from .env
    for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
        if not "%%A"=="" (
            set "%%A=%%B"
        )
    )
)

if not exist "data" mkdir "data"
if not exist "logs" mkdir "logs"

if not defined GOVEE_STATUS_FILE set "GOVEE_STATUS_FILE=%CD%\data\govee_status.json"
if not defined GOVEE_PID_FILE set "GOVEE_PID_FILE=%CD%\data\govee_service.pid"
if not defined RUUVI_STATUS_FILE set "RUUVI_STATUS_FILE=%CD%\data\ruuvi_status.json"
if not defined RUUVI_PID_FILE set "RUUVI_PID_FILE=%CD%\data\ruuvi_service.pid"

set "PYTHONUNBUFFERED=1"

echo Starting host BLE services...
echo.
echo Govee status file: %GOVEE_STATUS_FILE%
echo Ruuvi status file: %RUUVI_STATUS_FILE%
echo.

start "Govee Service" /min cmd /k "cd /d "%CD%" && set GOVEE_STATUS_FILE=%GOVEE_STATUS_FILE% && set GOVEE_PID_FILE=%GOVEE_PID_FILE% && .venv\Scripts\python.exe services\govee_service.py"
start "Ruuvi Service" /min cmd /k "cd /d "%CD%" && set RUUVI_STATUS_FILE=%RUUVI_STATUS_FILE% && set RUUVI_PID_FILE=%RUUVI_PID_FILE% && .venv\Scripts\python.exe scripts\ruuvi_collector.py"

echo Started Govee and Ruuvi services in minimized windows.
echo.
echo To verify status, check:
echo - %GOVEE_STATUS_FILE%
echo - %RUUVI_STATUS_FILE%