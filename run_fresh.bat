@echo off
setlocal
cd /d "%~dp0"

set MVT_DB_PATH=%~dp0db\sessions_fresh.db

if exist "%MVT_DB_PATH%" (
    echo [INFO] Cleaning up previous fresh session database...
    del /f /q "%MVT_DB_PATH%"
)

if exist ".venv\Scripts\python.exe" (
    echo [INFO] Running MedVoiceTrainer in FRESH start mode [virtual environment]...
    .venv\Scripts\python.exe main.py %*
    goto end
)

REM Fallback to python on PATH
where python >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    echo [INFO] Running MedVoiceTrainer in FRESH start mode [system Python]...
    python main.py %*
    goto end
)

echo [ERROR] Python not found on PATH.
echo Please install Python 3.11+ or create a virtual environment (.venv) first.
pause
exit /b 1

:end
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Application exited with error code %ERRORLEVEL%
    pause
)
