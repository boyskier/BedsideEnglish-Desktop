@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    echo [INFO] Running MedVoiceTrainer using virtual environment [DEV]...
    .venv\Scripts\python.exe main.py --dev %*
    goto end
)

REM Fallback to python on PATH
where python >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    echo [INFO] Running MedVoiceTrainer using system Python [DEV]...
    python main.py --dev %*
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
