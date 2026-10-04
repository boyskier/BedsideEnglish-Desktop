"""UI-22 completion gate (docs/parity/specs/UI-22.md) — the "Speaking Tutor" /
"English Coach" post-session tutor, its two entry modes (session-linked vs.
standalone), and the mode-dependent save/extraction routing.

Full replacement of the module's earlier Socratic-clinical-reflection debrief
(see the maintainer decision recorded in the spec card) — these tests cover
the new TutorPromptBuilder/LearnerProfile-driven screen, not the old one."""
import json
import threading
import tkinter as tk
from tkinter import ttk

import pytest


class _ImmediateThread:
    """A same-thread stand-in for ``threading.Thread`` used by every worker
    in ``DebriefWindow`` (reply generation, STT, TTS, extraction).

    Running many real Toplevels with real background threads back-to-back in
    one pytest process was observed to crash the interpreter on Windows: a
    worker thread's ``self.win.after(...)`` call racing a *different* test's
    window teardown, or a Tk object's ``__del__`` finalizing off the main
    thread, are both real Tcl/Tk footguns — not something these tests are
    about. Running the target inline keeps every assertion deterministic and
    exercises the exact same code path (the target function itself, and the
    ``.after()`` callback it schedules) without any of that fragility."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self._target = target
        self._args = args
        self._kwargs = kwargs or {}

    def start(self) -> None:
        if self._target is not None:
            self._target(*self._args, **self._kwargs)


@pytest.fixture(autouse=True)
def no_real_threads(monkeypatch):
    monkeypatch.setattr(threading, "Thread", _ImmediateThread)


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


@pytest.fixture()
def tmp_db(monkeypatch, tmp_path):
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "debrief_screen_test.db"))
    from app.db.database import init_db
    init_db()
    from app.db import queries
    queries.set_setting("feedback_backend", "demo")
    # Real TTS playback (pyttsx3/SAPI5 COM calls) is slow and, run back-to-back
    # across many tests in one process, has been observed to destabilize the
    # interpreter — no test here is about TTS itself, so keep it off.
    queries.set_setting("debrief_speak_replies", "false")


def _pump(root, ms=50):
    root.after(ms, root.quit)
    root.mainloop()


# ── Title / domain resolution (§표시 정보 1, §진입점) ────────────────────────

class TestTitleAndDomain:
    def test_clinical_session_shows_speaking_tutor(self, tk_root, tmp_db):
        from app.ui.debrief_window import DebriefWindow
        win = DebriefWindow(tk_root, {"id": 1, "raw_transcript": "[]"}, {})
        try:
            assert win.win.title() == "Speaking Tutor"
            assert win.everyday is False
        finally:
            win.win.destroy()

    def test_everyday_session_shows_english_coach(self, tk_root, tmp_db):
        from app.ui.debrief_window import DebriefWindow
        win = DebriefWindow(
            tk_root, {"id": 2, "raw_transcript": "[]", "analysis_domain": "everyday"}, {})
        try:
            assert win.win.title() == "English Coach"
            assert win.everyday is True
        finally:
            win.win.destroy()

    def test_standalone_always_shows_english_coach(self, tk_root, tmp_db):
        """Standalone always launches with everyday=False (Android:
        MainActivity's standalone call site hardcodes everyday=false), yet
        the title still reads "English Coach" — checked via `standalone`,
        not `everyday` (§상단바)."""
        from app.ui.debrief_window import DebriefWindow
        win = DebriefWindow(tk_root, standalone=True)
        try:
            assert win.win.title() == "English Coach"
            assert win.everyday is False
        finally:
            win.win.destroy()

    def test_bubble_label_matches_title_for_standalone(self, tk_root, tmp_db):
        """Desktop deviation from Android (documented in the spec): the chat
        bubble's sender label agrees with the topbar title for both
        `everyday` and `standalone`, instead of Android's bug where a
        standalone (everyday=false) session shows "English Coach" in the
        topbar but "SPEAKING TUTOR" on every bubble."""
        from app.ui.debrief_window import DebriefWindow
        win = DebriefWindow(tk_root, standalone=True)
        try:
            assert win._tutor_bubble_label() == "ENGLISH COACH"
        finally:
            win.win.destroy()


# ── Standalone pulls in no session material (§진입점) ───────────────────────

class TestStandaloneIsolation:
    def test_standalone_ignores_session_and_analysis(self, tk_root, tmp_db):
        from app.ui.debrief_window import DebriefWindow
        session = {"id": 99, "raw_transcript": json.dumps([{"role": "user", "text": "hi"}])}
        analysis = {"summary_feedback": "stale summary", "soap_note": "stale soap"}
        win = DebriefWindow(tk_root, session, analysis, standalone=True)
        try:
            assert win.transcript == []
            assert win.session_summary == ""
            assert win.soap_note == ""
        finally:
            win.win.destroy()

    def test_session_linked_pulls_summary_and_soap(self, tk_root, tmp_db):
        from app.ui.debrief_window import DebriefWindow
        session = {"id": 3, "raw_transcript": json.dumps([{"role": "user", "text": "hi"}])}
        analysis = {"summary_feedback": "Good history taking.", "soap_note": "S: ..."}
        win = DebriefWindow(tk_root, session, analysis)
        try:
            assert win.session_summary == "Good history taking."
            assert win.soap_note == "S: ..."
            assert win.transcript == [{"role": "user", "text": "hi"}]
        finally:
            win.win.destroy()

    def test_opener_differs_standalone_vs_session(self, tk_root, tmp_db):
        from app.analysis import tutor_prompt_builder as tpb
        from app.ui.debrief_window import DebriefWindow
        win_standalone = DebriefWindow(tk_root, standalone=True)
        win_session = DebriefWindow(tk_root, {"id": 4, "raw_transcript": "[]"}, {})
        try:
            assert win_standalone._messages[0]["content"] == tpb.standalone_opener()
            assert win_session._messages[0]["content"] == tpb.opener(False)
            assert win_standalone._messages[0]["content"] != win_session._messages[0]["content"]
        finally:
            win_standalone.win.destroy()
            win_session.win.destroy()


# ── STT availability gating (§빈/로딩/에러) ──────────────────────────────────

class TestVoiceAvailability:
    def test_no_stt_key_hides_mic_and_forces_typing_open(self, tk_root, tmp_db, monkeypatch):
        monkeypatch.setattr(
            "app.voice.dictation.resolve_stt_backend", lambda: None)
        from app.ui.debrief_window import DebriefWindow
        win = DebriefWindow(tk_root, {"id": 5, "raw_transcript": "[]"}, {})
        try:
            win.backend = "gemini"  # not demo, so the STT-key check applies
            win._setup_voice_availability()
            assert win._stt_available is False
            assert win.mic_btn.winfo_manager() != "pack"
            assert win._typed_row.winfo_manager() == "pack"
        finally:
            win.win.destroy()

    def test_stt_available_starts_with_typing_folded(self, tk_root, tmp_db, monkeypatch):
        monkeypatch.setattr(
            "app.voice.dictation.resolve_stt_backend", lambda: "gemini")
        from app.ui.debrief_window import DebriefWindow
        win = DebriefWindow(tk_root, {"id": 6, "raw_transcript": "[]"}, {})
        try:
            assert win._stt_available is True
            assert win.mic_btn.winfo_manager() == "pack"
            assert win._typed_row.winfo_manager() != "pack"
        finally:
            win.win.destroy()

    def test_toggle_typing_open_and_closed(self, tk_root, tmp_db, monkeypatch):
        monkeypatch.setattr(
            "app.voice.dictation.resolve_stt_backend", lambda: "gemini")
        from app.ui.debrief_window import DebriefWindow
        win = DebriefWindow(tk_root, {"id": 7, "raw_transcript": "[]"}, {})
        try:
            win._toggle_typed_input()
            assert win._typed_row.winfo_manager() == "pack"
            win._toggle_typed_input()
            assert win._typed_row.winfo_manager() != "pack"
        finally:
            win.win.destroy()


# ── Sending turns + save routing (§핵심 판단 — 모드별 저장 경로) ────────────────

class TestSendTurnAndSaveRouting:
    def test_session_linked_saves_chat_after_each_turn(self, tk_root, tmp_db):
        from app.db import queries
        from app.db.queries import create_session
        from app.ui.debrief_window import DebriefWindow
        sid = create_session("encounter", "Test", "cardio_001", None, "mock", {}, None)
        win = DebriefWindow(tk_root, {"id": sid, "raw_transcript": "[]"}, {})
        try:
            win._send_turn("I felt rushed during the encounter.")
            row = queries.get_session(sid)
            saved = json.loads(row["debrief_chat"])
            assert any(m.get("content") == "I felt rushed during the encounter." for m in saved)
        finally:
            win.win.destroy()

    def test_standalone_never_writes_debrief_chat(self, tk_root, tmp_db):
        from app.ui.debrief_window import DebriefWindow
        win = DebriefWindow(tk_root, standalone=True)
        try:
            win._send_turn("I felt rushed during the encounter.")
            assert win.session == {}  # nothing to attach a chat to
        finally:
            win.win.destroy()

    def test_send_turn_renders_user_bubble_and_locks_input_while_busy(self, tk_root, tmp_db):
        from app.ui.debrief_window import DebriefWindow
        win = DebriefWindow(tk_root, standalone=True)
        try:
            win._send_turn("A concrete reflection about my communication style today.")
            assert win._tutor_loading is True
            assert str(win.entry["state"]) == "disabled"
        finally:
            win.win.destroy()

    def test_reply_arrives_and_unlocks_input(self, tk_root, tmp_db):
        from app.ui.debrief_window import DebriefWindow
        win = DebriefWindow(tk_root, standalone=True)
        try:
            win._send_turn("A concrete reflection about my communication style today.")
            _pump(tk_root, 400)
            assert win._tutor_loading is False
            assert str(win.entry["state"]) == "normal"
            assert any(m["role"] == "assistant" for m in win._messages[1:])
        finally:
            win.win.destroy()

    def test_reply_error_becomes_bubble_not_persisted(self, tk_root, tmp_db, monkeypatch):
        from app.ui.debrief_window import DebriefWindow

        def _boom(*args, **kwargs):
            raise ValueError("GEMINI_API_KEY not set.")

        monkeypatch.setattr("app.analysis.analysis_providers.call_analysis", _boom)
        win = DebriefWindow(tk_root, standalone=True)
        try:
            win.backend = "gemini"  # non-demo, so _generate_tutor_reply calls call_analysis
            before = len(win._messages)
            win._send_turn("Something I want to reflect on today.")
            _pump(tk_root, 400)
            # An apology must appear in the UI but never get written back into
            # the message history that feeds the next prompt/extraction.
            assert not any("couldn't reply" in m.get("content", "") for m in win._messages)
            assert len(win._messages) == before + 1  # only the user's turn was recorded
        finally:
            win.win.destroy()


# ── Finish-lock + extraction (mode-dependent session id) ────────────────────

class TestFinishAndExtraction:
    def test_finish_locked_until_engagement_threshold(self, tk_root, tmp_db):
        from app.ui.debrief_window import DebriefWindow
        win = DebriefWindow(tk_root, standalone=True)
        try:
            assert str(win.finish_btn["state"]) == "disabled"
            win._messages.append({"role": "user", "content": "ok"})
            win._update_finish_lock()
            assert str(win.finish_btn["state"]) == "disabled"  # too short/too few turns
        finally:
            win.win.destroy()

    def test_finish_unlocks_after_real_engagement(self, tk_root, tmp_db):
        from app.ui.debrief_window import DebriefWindow
        win = DebriefWindow(tk_root, standalone=True)
        try:
            win._messages.append({
                "role": "user",
                "content": "I felt rushed when explaining the plan to the patient just now.",
            })
            win._messages.append({
                "role": "user",
                "content": "I will slow down and check understanding more carefully next time.",
            })
            win._update_finish_lock()
            assert str(win.finish_btn["state"]) == "normal"
        finally:
            win.win.destroy()

    def test_standalone_finish_extracts_with_null_session_id(self, tk_root, tmp_db):
        from app.db import queries
        from app.ui.debrief_window import DebriefWindow
        win = DebriefWindow(tk_root, standalone=True)
        try:
            win._messages.append({
                "role": "user",
                "content": "I felt rushed when explaining the plan to the patient just now.",
            })
            win._messages.append({
                "role": "user",
                "content": "I will slow down and check understanding more carefully next time.",
            })
            win._finish_debrief()
            _pump(tk_root, 500)
            assert win._insights_saved is True
            commitments = queries.get_open_commitments()
            assert commitments and commitments[0]["session_id"] is None
        finally:
            win.win.destroy()

    def test_session_linked_finish_attaches_session_id(self, tk_root, tmp_db):
        from app.db import queries
        from app.db.queries import create_session
        from app.ui.debrief_window import DebriefWindow
        sid = create_session("encounter", "Test", "cardio_001", None, "mock", {}, None)
        win = DebriefWindow(tk_root, {"id": sid, "raw_transcript": "[]"}, {})
        try:
            win._messages.append({
                "role": "user",
                "content": "I felt rushed when explaining the plan to the patient just now.",
            })
            win._messages.append({
                "role": "user",
                "content": "I will slow down and check understanding more carefully next time.",
            })
            win._finish_debrief()
            _pump(tk_root, 500)
            assert win._insights_saved is True
            commitments = queries.get_open_commitments()
            assert commitments and commitments[0]["session_id"] == sid
        finally:
            win.win.destroy()

    def test_close_without_explicit_finish_still_extracts(self, tk_root, tmp_db):
        """§액션 — extraction must run on every exit path, not just Finish."""
        from app.db import queries
        from app.ui.debrief_window import DebriefWindow
        win = DebriefWindow(tk_root, standalone=True)
        win._messages.append({
            "role": "user",
            "content": "I felt rushed when explaining the plan to the patient just now.",
        })
        win._messages.append({
            "role": "user",
            "content": "I will slow down and check understanding more carefully next time.",
        })
        win._on_close()
        _pump(tk_root, 500)
        assert queries.get_open_commitments()


# ── Dashboard standalone entry point ─────────────────────────────────────────

class TestDashboardEntryPoint:
    def test_open_standalone_coach_creates_standalone_window(self, tk_root, tmp_db, monkeypatch):
        from app.ui.dashboard_tab import DashboardTab
        opened = {}

        class _FakeDebriefWindow:
            def __init__(self, parent, session=None, analysis=None, *, standalone=False):
                opened["standalone"] = standalone
                opened["parent"] = parent

        monkeypatch.setattr("app.ui.debrief_window.DebriefWindow", _FakeDebriefWindow)
        tab = DashboardTab(tk_root)
        try:
            tab._open_standalone_coach()
            assert opened.get("standalone") is True
        finally:
            tab.frame.destroy()
