"""UI-12 wiring: the session mic bar and the debrief voice-mode meter both
show `VoiceWaveform` only while there's actually something to meter, and
flatten it (active=False, level=0) the instant that stops being true — the
same "hidden means nothing to show, not a stuck reading" contract the
standalone widget itself already guarantees (tests/test_voice_waveform.py)."""
import tkinter as tk
from tkinter import ttk

import pytest

from app.ui.session_base import SessionBase
from app.ui.voice_waveform import VoiceWaveform


@pytest.fixture()
def tk_root():
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no Tk display: {exc}")
    root.withdraw()
    yield root
    root.destroy()


def make_bare_session(tk_root) -> SessionBase:
    """A SessionBase with only the mic-status widgets real; everything else
    this method might touch is absent, and `_set_mic_status` must tolerate
    that (it already does, via getattr — this pins the contract)."""
    session = SessionBase.__new__(SessionBase)
    session._mic_label = ttk.Label(tk_root)
    session._mic_waveform = VoiceWaveform(tk_root)
    return session


class TestSessionMicBarVisibility:
    def test_listening_packs_the_waveform(self, tk_root):
        session = make_bare_session(tk_root)
        session._set_mic_status("listening", "🎤 Listening…")
        tk_root.update_idletasks()
        assert bool(session._mic_waveform.winfo_manager())

    def test_idle_hides_and_flattens_the_waveform(self, tk_root):
        session = make_bare_session(tk_root)
        session._set_mic_status("listening", "🎤 Listening…")
        session._mic_waveform.set_level(0.9, active=True)
        tk_root.update_idletasks()

        session._set_mic_status("idle", "🎤 Idle")
        tk_root.update_idletasks()

        assert not bool(session._mic_waveform.winfo_manager())
        assert session._mic_waveform._level == 0.0
        assert session._mic_waveform._active is False

    def test_speaking_also_hides_it(self, tk_root):
        session = make_bare_session(tk_root)
        session._set_mic_status("listening", "🎤 Listening…")
        session._set_mic_status("speaking", "🔊 AI Speaking…")
        tk_root.update_idletasks()
        assert not bool(session._mic_waveform.winfo_manager())

    def test_re_entering_listening_after_idle_shows_it_again(self, tk_root):
        session = make_bare_session(tk_root)
        session._set_mic_status("listening", "🎤 Listening…")
        session._set_mic_status("idle", "🎤 Idle")
        session._set_mic_status("listening", "🎤 Listening…")
        tk_root.update_idletasks()
        assert bool(session._mic_waveform.winfo_manager())

    def test_tolerates_a_session_with_no_waveform_attribute_yet(self, tk_root):
        # Mirrors how other tests construct a SessionBase via __new__ without
        # building the real UI (e.g. test_session_voice_recovery.py) — must
        # not crash just because _build_session_ui never ran.
        session = SessionBase.__new__(SessionBase)
        session._mic_label = ttk.Label(tk_root)
        session._set_mic_status("listening", "🎤 Listening…")  # must not raise


class TestDebriefMicMeterLifecycle:
    def test_waveform_widget_starts_unpacked(self, tk_root):
        input_frame = tk.Frame(tk_root)
        waveform = VoiceWaveform(input_frame, width=70, height=18)
        assert not waveform.winfo_ismapped()
        # Constructed the same way DebriefWindow._build_ui does; the class
        # itself is heavy to instantiate headlessly (needs a live session
        # dict, backend, DB), so this pins the widget's own default state
        # instead of the whole window.
        assert waveform._level == 0.0
        assert waveform._active is False
