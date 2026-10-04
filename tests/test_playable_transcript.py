"""UI-12 completion gate (docs/parity/specs/UI-12.md): the playable
transcript — narrator turns never get a speaker label, only learner turns
with a saved clip get a play button, AI text is safety-disclaimer-filtered
at read time (LOG-15) while learner/narrator text never is, and only one
clip plays at a time (a new play always replaces whatever was playing)."""
import wave

import pytest
import tkinter as tk

import config
from app.voice import learner_audio_store as store


@pytest.fixture
def base_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture()
def tk_root():
    from app.i18n import reset_for_tests
    reset_for_tests("en")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no Tk display: {exc}")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture(autouse=True)
def _reset_now_playing():
    from app.ui import playable_transcript
    playable_transcript._now_playing.clear()
    playable_transcript._now_playing["turn_key"] = None
    yield
    playable_transcript._now_playing.clear()
    playable_transcript._now_playing["turn_key"] = None


def voiced_pcm(frames: int = 30, amplitude: int = 900) -> bytes:
    out = bytearray()
    for index in range(frames * 320):
        value = amplitude if (index // 4) % 2 == 0 else -amplitude
        out += (value & 0xFFFF).to_bytes(2, "little")
    return bytes(out)


def save_clip(session_id: int, turn_index: int) -> str:
    clip = store.save_turn(session_id, turn_index, voiced_pcm())
    assert clip is not None
    return clip["relativePath"]


def _widgets(widget, kind):
    found = [w for w in widget.winfo_children() if isinstance(w, kind)]
    for child in widget.winfo_children():
        found.extend(_widgets(child, kind))
    return found


def _label_texts(widget) -> list[str]:
    return [w.cget("text") for w in _widgets(widget, tk.Label) if w.cget("text")]


class TestNarratorTurn:
    def test_no_speaker_label_and_centered_italic(self, tk_root):
        from app.ui.playable_transcript import render_playable_transcript
        frame = tk.Frame(tk_root)
        render_playable_transcript(frame, [
            {"role": "narrator", "text": "[SCENE CHANGE] The nurse walks in."},
        ])
        tk_root.update_idletasks()
        labels = _widgets(frame, tk.Label)
        assert len(labels) == 1
        assert labels[0].cget("text") == "[SCENE CHANGE] The nurse walks in."
        assert labels[0].cget("justify") == tk.CENTER
        assert "italic" in labels[0].cget("font")

    def test_narrator_text_is_never_disclaimer_filtered(self, tk_root, base_dir):
        from app.ui.playable_transcript import render_playable_transcript
        text = "This is not medical advice, the scene simply changes."
        frame = tk.Frame(tk_root)
        render_playable_transcript(frame, [{"role": "narrator", "text": text}])
        tk_root.update_idletasks()
        assert _label_texts(frame) == [text]

    def test_no_play_button_on_narrator_turn(self, tk_root):
        from app.ui.playable_transcript import render_playable_transcript
        frame = tk.Frame(tk_root)
        render_playable_transcript(frame, [{"role": "narrator", "text": "Time passes."}])
        tk_root.update_idletasks()
        buttons = _widgets(frame, tk.Button)
        assert buttons == []


class TestLearnerTurnWithAudio:
    def test_play_button_and_you_label_and_hint(self, tk_root, base_dir):
        from app.ui.playable_transcript import render_playable_transcript
        rel_path = save_clip(1, 0)
        frame = tk.Frame(tk_root)
        render_playable_transcript(frame, [
            {"role": "user", "text": "The pain started yesterday.",
             store.TRANSCRIPT_AUDIO_KEY: rel_path},
        ])
        tk_root.update_idletasks()
        texts = _label_texts(frame)
        assert any(t == "You" for t in texts)
        assert any("tap to play" in t and "hold to copy" in t for t in texts)
        assert any(t == "The pain started yesterday." for t in texts)
        buttons = _widgets(frame, tk.Button)
        assert len(buttons) == 1
        assert buttons[0].cget("text") == "▶"

    def test_hint_includes_clip_duration(self, tk_root, base_dir):
        from app.ui.playable_transcript import render_playable_transcript
        rel_path = save_clip(1, 0)
        frame = tk.Frame(tk_root)
        render_playable_transcript(frame, [
            {"role": "user", "text": "hi", store.TRANSCRIPT_AUDIO_KEY: rel_path},
        ])
        tk_root.update_idletasks()
        texts = _label_texts(frame)
        assert any(":" in t and "tap to play" in t for t in texts)


class TestLearnerTurnWithoutAudio:
    def test_no_play_button_and_no_audio_notice(self, tk_root, base_dir):
        from app.ui.playable_transcript import render_playable_transcript
        frame = tk.Frame(tk_root)
        render_playable_transcript(frame, [
            {"role": "user", "text": "Something the mic missed."},
        ])
        tk_root.update_idletasks()
        assert _widgets(frame, tk.Button) == []
        texts = _label_texts(frame)
        assert "No audio for this turn." in texts
        assert any(t.strip() == "hold to copy" for t in texts)
        # text itself is always preserved, audio or not
        assert "Something the mic missed." in texts

    def test_a_broken_containment_path_degrades_to_no_audio(self, tk_root, base_dir):
        from app.ui.playable_transcript import render_playable_transcript
        frame = tk.Frame(tk_root)
        render_playable_transcript(frame, [
            {"role": "user", "text": "hi", store.TRANSCRIPT_AUDIO_KEY: "../../etc/passwd"},
        ])
        tk_root.update_idletasks()
        assert _widgets(frame, tk.Button) == []
        assert "No audio for this turn." in _label_texts(frame)


class TestAiTurn:
    def test_ai_label_and_disclaimer_stripped_from_body(self, tk_root):
        from app.ui.playable_transcript import render_playable_transcript
        raw = ("The bloating is mostly in my stomach. "
               "This information is not medical advice or a diagnosis.")
        frame = tk.Frame(tk_root)
        render_playable_transcript(frame, [{"role": "assistant", "text": raw}])
        tk_root.update_idletasks()
        texts = _label_texts(frame)
        assert any(t == "AI" for t in texts)
        assert not any("not medical advice" in t for t in texts)
        assert any(t.startswith("The bloating is mostly in my stomach.") for t in texts)

    def test_ai_turn_never_gets_a_play_button_even_with_a_stray_audio_key(self, tk_root, base_dir):
        from app.ui.playable_transcript import render_playable_transcript
        rel_path = save_clip(1, 0)
        frame = tk.Frame(tk_root)
        render_playable_transcript(frame, [
            {"role": "assistant", "text": "Hello.", store.TRANSCRIPT_AUDIO_KEY: rel_path},
        ])
        tk_root.update_idletasks()
        assert _widgets(frame, tk.Button) == []


class TestMultipleTurns:
    def test_dividers_separate_every_turn_but_the_first(self, tk_root):
        from app.ui.playable_transcript import render_playable_transcript
        frame = tk.Frame(tk_root)
        render_playable_transcript(frame, [
            {"role": "user", "text": "one"},
            {"role": "assistant", "text": "two"},
            {"role": "narrator", "text": "three"},
        ])
        tk_root.update_idletasks()
        dividers = [w for w in frame.winfo_children()
                    if isinstance(w, tk.Frame) and int(w.cget("height")) == 1]
        assert len(dividers) == 2

    def test_empty_transcript_renders_nothing(self, tk_root):
        from app.ui.playable_transcript import render_playable_transcript
        frame = tk.Frame(tk_root)
        render_playable_transcript(frame, [])
        tk_root.update_idletasks()
        assert frame.winfo_children() == []


class TestFormatAndClipDuration:
    def test_format_duration_pads_seconds(self):
        from app.ui.playable_transcript import _format_duration
        assert _format_duration(7) == "0:07"
        assert _format_duration(65) == "1:05"
        assert _format_duration(-3) == "0:00"

    def test_clip_duration_reads_a_real_wav(self, base_dir):
        from app.ui.playable_transcript import _clip_duration
        rel_path = save_clip(1, 0)
        abs_path = store.resolve(rel_path)
        duration = _clip_duration(abs_path)
        assert duration is not None and duration > 0

    def test_clip_duration_is_none_for_a_missing_file(self, tmp_path):
        from app.ui.playable_transcript import _clip_duration
        assert _clip_duration(str(tmp_path / "nope.wav")) is None


class TestPlayOrStop:
    def test_backend_unavailable_shows_error_and_leaves_button_untouched(
            self, tk_root, base_dir, monkeypatch):
        from app.ui import playable_transcript as pt
        monkeypatch.setattr("app.voice.audio_io.sounddevice_available", lambda: False)
        rel_path = save_clip(1, 0)
        abs_path = store.resolve(rel_path)
        button = tk.Button(tk_root, text="▶")
        error_var = tk.StringVar()
        error_label = tk.Label(tk_root, textvariable=error_var)

        pt._play_or_stop(0, abs_path, button, error_var, error_label)

        assert error_var.get() == "Playback unavailable."
        assert button.cget("text") == "▶"
        assert pt._now_playing["turn_key"] is None

    def test_successful_play_flips_button_to_pause_and_records_turn_key(
            self, tk_root, base_dir, monkeypatch):
        from app.ui import playable_transcript as pt
        monkeypatch.setattr("app.voice.audio_io.sounddevice_available", lambda: True)
        played = {}
        monkeypatch.setattr("sounddevice.play", lambda samples, samplerate: played.update(
            samplerate=samplerate))
        monkeypatch.setattr("sounddevice.stop", lambda: None)
        rel_path = save_clip(1, 0)
        abs_path = store.resolve(rel_path)
        button = tk.Button(tk_root, text="▶")
        error_var = tk.StringVar()
        error_label = tk.Label(tk_root, textvariable=error_var)

        pt._play_or_stop(0, abs_path, button, error_var, error_label)

        assert button.cget("text") == "⏸"
        assert pt._now_playing["turn_key"] == 0
        assert played["samplerate"] == store.SAMPLE_RATE

    def test_tapping_the_same_turn_again_stops_it(self, tk_root, base_dir, monkeypatch):
        from app.ui import playable_transcript as pt
        monkeypatch.setattr("app.voice.audio_io.sounddevice_available", lambda: True)
        monkeypatch.setattr("sounddevice.play", lambda samples, samplerate: None)
        stopped = {"n": 0}
        monkeypatch.setattr("sounddevice.stop", lambda: stopped.__setitem__("n", stopped["n"] + 1))
        rel_path = save_clip(1, 0)
        abs_path = store.resolve(rel_path)
        button = tk.Button(tk_root, text="▶")
        error_var = tk.StringVar()
        error_label = tk.Label(tk_root, textvariable=error_var)

        pt._play_or_stop(0, abs_path, button, error_var, error_label)
        assert button.cget("text") == "⏸"
        pt._play_or_stop(0, abs_path, button, error_var, error_label)

        assert button.cget("text") == "▶"
        assert pt._now_playing["turn_key"] is None
        assert stopped["n"] >= 1

    def test_playing_a_second_turn_reverts_the_first_turns_button(
            self, tk_root, base_dir, monkeypatch):
        from app.ui import playable_transcript as pt
        monkeypatch.setattr("app.voice.audio_io.sounddevice_available", lambda: True)
        monkeypatch.setattr("sounddevice.play", lambda samples, samplerate: None)
        monkeypatch.setattr("sounddevice.stop", lambda: None)
        rel_path = save_clip(1, 0)
        abs_path = store.resolve(rel_path)
        button_a = tk.Button(tk_root, text="▶")
        button_b = tk.Button(tk_root, text="▶")
        error_var = tk.StringVar()
        error_label = tk.Label(tk_root, textvariable=error_var)

        pt._play_or_stop(0, abs_path, button_a, error_var, error_label)
        assert button_a.cget("text") == "⏸"

        pt._play_or_stop(1, abs_path, button_b, error_var, error_label)

        assert button_a.cget("text") == "▶"
        assert button_b.cget("text") == "⏸"
        assert pt._now_playing["turn_key"] == 1

    def test_a_corrupted_clip_shows_an_error_and_clears_now_playing(
            self, tk_root, tmp_path, monkeypatch):
        from app.ui import playable_transcript as pt
        monkeypatch.setattr("app.voice.audio_io.sounddevice_available", lambda: True)
        monkeypatch.setattr("sounddevice.stop", lambda: None)
        bad_path = tmp_path / "broken.wav"
        bad_path.write_bytes(b"not a real wav file")
        button = tk.Button(tk_root, text="▶")
        error_var = tk.StringVar()
        error_label = tk.Label(tk_root, textvariable=error_var)

        pt._play_or_stop(0, str(bad_path), button, error_var, error_label)

        assert "damaged" in error_var.get() or "missing" in error_var.get()
        assert pt._now_playing["turn_key"] is None
