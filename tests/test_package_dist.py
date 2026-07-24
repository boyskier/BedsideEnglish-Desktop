from pathlib import Path

import package_dist


def test_packaging_excludes_generated_listening_cache(tmp_path, monkeypatch):
    root = tmp_path / "source"
    dist = root / "dist" / "MedVoiceTrainer"
    (root / "data" / "listening_audio_cache").mkdir(parents=True)
    (root / "data" / "listening_audio_cache" / "developer.wav").write_bytes(b"private cache")
    (root / "data" / "listening_drills.json").write_text("{}", encoding="utf-8")
    dist.mkdir(parents=True)

    monkeypatch.setattr(package_dist, "ROOT", str(root))
    monkeypatch.setattr(package_dist, "DIST", str(dist))
    assert package_dist.main() == 0

    assert (dist / "data" / "listening_drills.json").exists()
    assert (dist / "data" / "listening_audio_cache").is_dir()
    assert not (dist / "data" / "listening_audio_cache" / "developer.wav").exists()
    assert (dist / ".env").read_text(encoding="utf-8") == (
        "GEMINI_API_KEY=\nANTHROPIC_API_KEY=\nOPENAI_API_KEY=\n"
    )

