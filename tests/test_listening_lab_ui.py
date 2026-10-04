import math
import struct
import time
import tkinter as tk

import pytest


def _pcm(seconds=0.2, rate=24000):
    count = int(seconds * rate)
    samples = [int(4000 * math.sin(2 * math.pi * 240 * i / rate)) for i in range(count)]
    return struct.pack(f"<{count}h", *samples)


@pytest.mark.parametrize("language", ["en", "ko"])
def test_listening_lab_opens_and_worker_results_land_on_tk_thread(
    tmp_path, monkeypatch, language,
):
    """Network-free visual smoke test for both shipped Listening Lab locales."""
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    try:
        import config
        from app.db.database import init_db
        from app.i18n import reset_for_tests
        import app.ui.listening_lab_window as module

        monkeypatch.setattr(config, "DB_PATH", str(tmp_path / f"{language}.db"))
        init_db()
        reset_for_tests(language)
        pcm = _pcm()
        monkeypatch.setattr(
            module,
            "synthesize_listening_audio",
            lambda drill, accent, pace, voice: (
                pcm, 24000, {"source": "ui_test", "model": "none"}
            ),
        )

        lab = module.ListeningLabWindow(root)
        deadline = time.monotonic() + 2.0
        while lab._loading and time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        root.update_idletasks()

        assert lab._loading is False
        assert lab._clean_pcm == pcm
        assert lab.win.winfo_reqwidth() <= 860
        # The window is a fixed 860x700; its required content height sits right at
        # that boundary and jitters a few pixels run-to-run depending on font
        # metrics (this asserted == 700 exactly and flaked ~30% of runs). Allow a
        # small margin so it catches real layout blowups without failing on
        # sub-pixel font rounding.
        assert lab.win.winfo_reqheight() <= 720
        assert "리스닝" in lab.win.title() if language == "ko" else "Listening Lab" in lab.win.title()
        assert str(lab._reveal_btn["state"]) == "disabled"
        lab._reveal()
        assert lab._reveal_count == 0
        assert lab._current["transcript"] not in lab._result.get("1.0", tk.END)
        lab._on_close()
        root.update_idletasks()
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def _open_lab(tmp_path, monkeypatch, pcm=None):
    """Shared setup: a keyless-safe Listening Lab with synthesis stubbed out
    and the generation worker already drained onto the Tk thread."""
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    import config
    from app.db.database import init_db
    from app.i18n import reset_for_tests
    import app.ui.listening_lab_window as module

    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "lab_ui.db"))
    init_db()
    reset_for_tests("en")
    pcm = pcm if pcm is not None else _pcm()
    monkeypatch.setattr(
        module, "synthesize_listening_audio",
        lambda drill, accent, pace, voice: (pcm, 24000, {"source": "ui_test", "model": "none"}),
    )
    lab = module.ListeningLabWindow(root)
    deadline = time.monotonic() + 2.0
    while lab._loading and time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    return root, lab


# ── UI-23 §재생 로직 — accent/voice re-synthesizes in place, locks post-commit

class TestVoiceChoiceResynthesis:
    def test_changing_accent_resynthesizes_same_drill_not_a_new_one(self, tmp_path, monkeypatch):
        root, lab = _open_lab(tmp_path, monkeypatch)
        try:
            drill_before = lab._current
            # Force a different accent selection than whatever was picked.
            other_label = next(
                label for label, code in lab._accent_labels.items()
                if code not in ("random", lab._accent)
            )
            lab._accent_var.set(other_label)
            lab._on_voice_choice_changed()
            deadline = time.monotonic() + 2.0
            while lab._loading and time.monotonic() < deadline:
                root.update()
                time.sleep(0.01)
            assert lab._current is drill_before  # same drill, not re-picked
            assert lab._accent == lab._accent_labels[other_label]
        finally:
            lab._on_close()
            root.destroy()

    def test_voice_choice_ignored_without_a_current_drill(self, tmp_path, monkeypatch):
        root, lab = _open_lab(tmp_path, monkeypatch)
        try:
            lab._current = None
            lab._loading = False
            lab._on_voice_choice_changed()  # must not raise with nothing to resynthesize
        finally:
            lab._on_close()
            root.destroy()

    def test_dropdowns_lock_after_commit_and_unlock_on_new_drill(self, tmp_path, monkeypatch):
        root, lab = _open_lab(tmp_path, monkeypatch)
        try:
            for var in lab._detail_answer_vars.values():
                var.set("something")
            lab._commit()
            assert str(lab._accent_combo["state"]) == "disabled"
            assert str(lab._narrator_combo["state"]) == "disabled"

            lab._new_drill()
            deadline = time.monotonic() + 2.0
            while lab._loading and time.monotonic() < deadline:
                root.update()
                time.sleep(0.01)
            assert str(lab._accent_combo["state"]) == "readonly"
            assert str(lab._narrator_combo["state"]) == "readonly"
        finally:
            lab._on_close()
            root.destroy()

    def test_voice_choice_change_ignored_after_commit(self, tmp_path, monkeypatch):
        root, lab = _open_lab(tmp_path, monkeypatch)
        try:
            for var in lab._detail_answer_vars.values():
                var.set("something")
            lab._commit()
            clip_after_commit = lab._challenge_pcm
            lab._on_voice_choice_changed()
            assert lab._challenge_pcm == clip_after_commit  # untouched
        finally:
            lab._on_close()
            root.destroy()


# ── UI-23 §표시 정보 5 — Play/Stop is one toggle, not two actions ───────────

class TestPlayStopToggle:
    def test_play_then_stop_via_same_button(self, tmp_path, monkeypatch):
        root, lab = _open_lab(tmp_path, monkeypatch)
        try:
            lab._toggle_play()
            assert lab._playing is True
            assert "Stop" in lab._play_btn["text"]
            lab._toggle_play()
            assert lab._playing is False
            assert "Play" in lab._play_btn["text"]
        finally:
            lab._on_close()
            root.destroy()


# ── UI-23 §빈/로딩/에러 — synthesizing disables the other playback buttons ──

class TestLoadingDisablesPlaybackButtons:
    def test_buttons_disabled_while_generating_reenabled_when_ready(self, tmp_path, monkeypatch):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            pytest.skip(f"Tk display unavailable: {exc}")
        root.withdraw()
        import config
        from app.db.database import init_db
        from app.i18n import reset_for_tests
        import app.ui.listening_lab_window as module

        monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "lab_ui2.db"))
        init_db()
        reset_for_tests("en")
        pcm = _pcm()
        monkeypatch.setattr(
            module, "synthesize_listening_audio",
            lambda drill, accent, pace, voice: (pcm, 24000, {"source": "ui_test", "model": "none"}),
        )
        lab = module.ListeningLabWindow(root)
        try:
            # Caught mid-generation, before the worker's result is drained.
            assert lab._loading is True
            assert str(lab._play_btn["state"]) == "disabled"
            assert str(lab._repeat_btn["state"]) == "disabled"
            assert str(lab._slower_btn["state"]) == "disabled"
            assert str(lab._clean_btn["state"]) == "disabled"

            deadline = time.monotonic() + 2.0
            while lab._loading and time.monotonic() < deadline:
                root.update()
                time.sleep(0.01)
            assert str(lab._play_btn["state"]) == "normal"
            assert str(lab._repeat_btn["state"]) == "normal"
            assert str(lab._slower_btn["state"]) == "normal"
            assert str(lab._clean_btn["state"]) == "normal"
        finally:
            lab._on_close()
            root.destroy()
