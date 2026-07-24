"""Post-PyInstaller packaging — stage runtime files next to the frozen exe.

Shared by ``build.sh`` and the GitHub Actions CI so every platform produces an
identical distribution layout (``build.bat`` does the same steps inline for
historical reasons).

Why this is needed: the app loads ``data/``, ``.env`` and ``db/`` from *next to
the executable* (``config.get_base_dir`` returns the exe's directory in frozen
builds), so those must live in the ``dist`` folder rather than inside the
PyInstaller bundle. (UI locale files are different — those are bundled into the
executable via ``MedVoiceTrainer.spec`` ``datas`` and need no staging here.)
"""
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(ROOT, "dist", "MedVoiceTrainer")


def main() -> int:
    if not os.path.isdir(DIST):
        print(f"[ERROR] {DIST} not found -- run PyInstaller (MedVoiceTrainer.spec) first.")
        return 1

    # data/ — cases, interview banks, rubrics, wordlists. Loaded from disk at
    # runtime. Generated TTS is a machine-local cache: never ship a developer's
    # cached audio or make the installer size depend on prior practice.
    src_data = os.path.join(ROOT, "data")
    if os.path.isdir(src_data):
        shutil.copytree(
            src_data,
            os.path.join(DIST, "data"),
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("listening_audio_cache", "__pycache__"),
        )
        print("[OK] data/ copied")

    # A clean template .env so we never ship developer keys; the onboarding
    # wizard / Preferences fill these in for the user.
    with open(os.path.join(DIST, ".env"), "w", encoding="utf-8") as f:
        f.write("GEMINI_API_KEY=\nANTHROPIC_API_KEY=\nOPENAI_API_KEY=\n")
    print("[OK] clean template .env written")

    # Runtime working dirs the app expects to exist.
    for rel in (
        "db/backups", "db/cost_reports", "data/custom", "data/listening_audio_cache",
    ):
        os.makedirs(os.path.join(DIST, *rel.split("/")), exist_ok=True)

    # Optional docs to ship alongside the app.
    for name in ("USER_GUIDE_KO.md", "USER_GUIDE_EN.md", "README.md", "LICENSE"):
        src = os.path.join(ROOT, name)
        if os.path.exists(src):
            shutil.copy(src, os.path.join(DIST, name))

    print("[OK] packaging complete ->", DIST)
    return 0


if __name__ == "__main__":
    sys.exit(main())
