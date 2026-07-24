#!/usr/bin/env bash
# MedVoiceTrainer build script for macOS / Linux.
# Mirrors build.bat: sets up a venv, installs deps, runs tests, builds with
# PyInstaller via MedVoiceTrainer.spec, then stages runtime files.
set -euo pipefail

cd "$(dirname "$0")"

echo "============================================================"
echo " MedVoiceTrainer Build Script (macOS / Linux)"
echo "============================================================"

# 1/4 — virtual environment
echo "[1/4] Setting up virtual environment..."
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip --quiet
pip install -r requirements.txt --quiet
pip install pyinstaller pytest --quiet
echo "[OK] Packages installed"

# 2/4 — tests (headless via Xvfb on Linux if available)
echo "[2/4] Running tests..."
if [ "$(uname)" = "Linux" ] && command -v xvfb-run >/dev/null 2>&1; then
  xvfb-run -a python -m pytest tests/ -q --tb=short || echo "[WARNING] Some tests failed."
else
  python -m pytest tests/ -q --tb=short || echo "[WARNING] Some tests failed."
fi

# 3/4 — build
echo "[3/4] Building executable..."
rm -rf dist/MedVoiceTrainer build
pyinstaller --noconfirm MedVoiceTrainer.spec
echo "[OK] Executable built"

# 4/4 — stage data/, template .env, runtime dirs
echo "[4/4] Packaging data files..."
python package_dist.py

echo
echo "============================================================"
echo " BUILD COMPLETE"
echo "============================================================"
echo " App: $(pwd)/dist/MedVoiceTrainer/MedVoiceTrainer"
echo " Edit dist/MedVoiceTrainer/.env to add your GEMINI_API_KEY,"
echo " or just launch the app and use the onboarding wizard."
