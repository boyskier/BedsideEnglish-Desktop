"""Release inputs that must survive a clean clone."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_pyinstaller_spec_is_present_and_explicitly_unignored():
    spec = ROOT / "MedVoiceTrainer.spec"
    ignore_rules = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert spec.is_file()
    assert "!MedVoiceTrainer.spec" in ignore_rules
    assert "MedVoiceTrainer.spec" in (ROOT / "build.bat").read_text(encoding="utf-8")
    assert "MedVoiceTrainer.spec" in (ROOT / "build.sh").read_text(encoding="utf-8")


def test_live_provider_dependencies_pin_tested_major_versions():
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "google-genai>=2.0,<3.0" in requirements
    assert "openai>=2.0,<3.0" in requirements
    assert "websockets>=12.0,<17.0" in requirements
