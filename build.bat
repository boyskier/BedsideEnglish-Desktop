@echo off
setlocal

echo ============================================================
echo  MedVoiceTrainer Build Script
echo ============================================================
echo.

REM Check Python
where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found. Install Python 3.11+ from python.org
    pause
    exit /b 1
)
python --version
echo [OK] Python found
echo.

REM Set up virtual environment
echo [1/4] Setting up virtual environment...
if exist ".venv" goto venv_exists
echo Creating virtual environment (.venv)...
python -m venv .venv
if errorlevel 1 (
    echo [ERROR] Failed to create virtual environment.
    pause
    exit /b 1
)
:venv_exists

echo Installing/updating packages in .venv...
.venv\Scripts\python.exe -m pip install --upgrade pip --quiet
if errorlevel 1 (
    echo [WARNING] Failed to upgrade pip. Continuing...
)

.venv\Scripts\python.exe -m pip install -r requirements.txt --quiet
if errorlevel 1 (
    echo [ERROR] Failed to install requirements in virtual environment. Check internet connection.
    pause
    exit /b 1
)

.venv\Scripts\python.exe -m pip show pyinstaller >nul 2>&1
if errorlevel 1 (
    echo Installing PyInstaller in .venv...
    .venv\Scripts\python.exe -m pip install pyinstaller --quiet
    if errorlevel 1 (
        echo [ERROR] Failed to install PyInstaller.
        pause
        exit /b 1
    )
)

.venv\Scripts\python.exe -m pip show pytest >nul 2>&1
if errorlevel 1 (
    echo Installing pytest in .venv...
    .venv\Scripts\python.exe -m pip install pytest --quiet
    if errorlevel 1 (
        echo [ERROR] Failed to install pytest.
        pause
        exit /b 1
    )
)

echo [OK] Packages installed
echo.

REM Run tests
echo [2/4] Running tests...
.venv\Scripts\python.exe -m pytest tests/ -q --tb=short
if not errorlevel 1 goto tests_passed
echo.
echo [WARNING] Some tests failed. Continue? (Y/N)
set CONT=N
set /p CONT=
if /i "%CONT%" NEQ "Y" (
    echo Build cancelled.
    pause
    exit /b 1
)
:tests_passed
echo [OK] Tests done
echo.

REM Clean previous build
echo [3/4] Building executable...
if exist "dist\MedVoiceTrainer" rmdir /s /q "dist\MedVoiceTrainer"
if exist "build" rmdir /s /q "build"

REM Build from the spec so the bundle stays consistent across build.bat,
REM build.sh and CI. The spec bundles app/i18n/locales (i18n) and deliberately
REM does NOT exclude urllib/http/email (the telemetry sender needs them frozen).
.venv\Scripts\python.exe -m PyInstaller --noconfirm MedVoiceTrainer.spec

if errorlevel 1 (
    echo [ERROR] PyInstaller failed.
    pause
    exit /b 1
)
echo [OK] Executable built
echo.

REM Package data files
echo [4/4] Packaging data files...
.venv\Scripts\python.exe package_dist.py
if errorlevel 1 (
    echo [ERROR] Packaging runtime files failed.
    pause
    exit /b 1
)
set DIST_DIR=dist\MedVoiceTrainer

echo.
echo ============================================================
echo  BUILD COMPLETE
echo ============================================================
echo.
echo  Executable: %CD%\%DIST_DIR%\MedVoiceTrainer.exe
echo.
echo  IMPORTANT: Edit .env before running:
echo    %CD%\%DIST_DIR%\.env
echo  Add your GEMINI_API_KEY and ANTHROPIC_API_KEY
echo.
echo  Press any key to launch...
pause >nul
start "" "%DIST_DIR%\MedVoiceTrainer.exe"
