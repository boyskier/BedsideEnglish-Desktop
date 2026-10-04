"""UI-12 wiring: the Transcript group this item added to FeedbackWindow — the
one place both of its Android entry points (`FeedbackScreen.kt` fresh after a
session, `HistoryScreen.kt` reopening a past one) actually converge on the
desktop, since History's "view feedback" just reopens this same window
(app/ui/history_tab.py::_view_feedback).

UI-17 replaced the Notebook this test used to inspect with a 6-group
accordion (docs/parity/specs/UI-17.md) — TRANSCRIPT is a section that starts
collapsed, so these tests expand it before asserting on its body."""
import json
import tkinter as tk

import pytest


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
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "feedback_test.db"))
    from app.db.database import init_db
    init_db()


def _expand_transcript(win):
    from app.ui.feedback_layout import FeedbackSection
    win._toggle_section(FeedbackSection.TRANSCRIPT)
    return win._accordion_cards[FeedbackSection.TRANSCRIPT].body


def _all_texts(widget) -> list[str]:
    texts = [widget[k] for k in ("text",) if k in widget.keys()]
    for child in widget.winfo_children():
        texts += _all_texts(child)
    return texts


class TestTranscriptSectionWiring:
    def test_section_appears_in_accordion(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        from app.ui.feedback_layout import FeedbackSection
        session = {"id": 1, "raw_transcript": "[]"}
        win = FeedbackWindow(tk_root, session=session, analysis={})
        tk_root.update_idletasks()
        try:
            assert FeedbackSection.TRANSCRIPT in win._accordion_cards
        finally:
            win.win.destroy()

    def test_expanding_renders_the_session_transcript(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        session = {
            "id": 1,
            "raw_transcript": json.dumps([
                {"role": "user", "text": "The pain started yesterday."},
                {"role": "assistant", "text": "I see. Tell me more."},
            ]),
        }
        win = FeedbackWindow(tk_root, session=session, analysis={})
        tk_root.update_idletasks()
        try:
            body = _expand_transcript(win)
            assert any("pain started yesterday" in t for t in _all_texts(body))
        finally:
            win.win.destroy()

    def test_empty_transcript_shows_the_no_transcript_message_not_a_crash(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        session = {"id": 1, "raw_transcript": "[]"}
        win = FeedbackWindow(tk_root, session=session, analysis={})
        tk_root.update_idletasks()
        try:
            body = _expand_transcript(win)
            assert any("No transcript" in t for t in _all_texts(body))
        finally:
            win.win.destroy()

    def test_malformed_raw_transcript_does_not_crash_the_window(self, tk_root, tmp_db):
        from app.ui.feedback_window import FeedbackWindow
        session = {"id": 1, "raw_transcript": "{not valid json"}
        win = FeedbackWindow(tk_root, session=session, analysis={})
        tk_root.update_idletasks()
        try:
            body = _expand_transcript(win)
            assert any("No transcript" in t for t in _all_texts(body))
        finally:
            win.win.destroy()

    def test_demo_mode_still_renders_the_transcript_not_a_locked_panel(self, tk_root, tmp_db):
        # Transcript is the raw record of what was said, not an AI insight —
        # unlike Corrections/SOAP/Shadowing it is not paywalled in the demo
        # (see the comment in feedback_window._build_transcript_tab).
        from app.ui.feedback_window import FeedbackWindow
        session = {
            "id": 1,
            "raw_transcript": json.dumps([{"role": "user", "text": "hello there"}]),
        }
        win = FeedbackWindow(tk_root, session=session, analysis={"_demo": True})
        tk_root.update_idletasks()
        try:
            body = _expand_transcript(win)
            assert any("hello there" in t for t in _all_texts(body))
        finally:
            win.win.destroy()
