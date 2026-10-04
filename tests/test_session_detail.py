"""UI-19's SessionDetailScreen completion gate.

Desktop has no separate "session detail" widget — the spec's own ★ note says
to share UI-17's rendering layer rather than build a second one, and History
already does exactly that: "View Feedback" and "Retry Analysis" both open the
very same FeedbackWindow a live session's End & Analyze opens (UI-17/UI-27's
FIX-tab triage code is therefore automatically retroactive — no separate
"history mode" triage implementation exists or is needed)."""
import json
import tkinter as tk

import pytest
from tkinter import ttk
from unittest.mock import Mock, patch


@pytest.fixture()
def tk_root():
    from app.i18n import reset_for_tests
    reset_for_tests("en")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no Tk display: {exc}")
    yield root
    root.destroy()


@pytest.fixture()
def tmp_db(monkeypatch, tmp_path):
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "session_detail_test.db"))
    from app.db.database import init_db
    init_db()


@pytest.fixture()
def tab(tk_root, tmp_db):
    nb = ttk.Notebook(tk_root)
    from app.ui.history_tab import HistoryTab
    t = HistoryTab(nb)
    nb.add(t.frame, text="History")
    tk_root.update()
    yield t


def _insert_analyzed_session(corrections=None):
    from app.db.queries import get_connection
    conn = get_connection()
    conn.execute(
        """INSERT INTO sessions (mode, case_name, case_id, raw_case_json, raw_transcript,
           raw_claude_response, corrections, analysis_domain, created_at, voice_backend,
           duration_seconds)
           VALUES ('encounter', 'cardio_001', 'cardio_001', ?, ?, ?, ?, 'clinical',
           datetime('now'), 'demo', 42)""",
        (
            json.dumps({"patient_name": "Mr Test"}),
            json.dumps([{"role": "student", "text": "hello"}]),
            json.dumps({"overall_scores": {"grammar": 7}, "corrections": corrections or []}),
            json.dumps(corrections or []),
        ),
    )
    conn.commit()
    session_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    conn.close()
    return session_id


def test_view_feedback_opens_the_same_feedback_window_class(tab):
    sid = _insert_analyzed_session()
    tab.refresh()
    tab.frame.update()
    tab._tree.selection_set(str(sid))
    tab._on_select()

    import app.ui.feedback_window as fw
    with patch.object(fw, "FeedbackWindow") as FW:
        tab._view_feedback()
    FW.assert_called_once()
    _, kwargs = FW.call_args
    assert kwargs["session"]["id"] == sid


def test_retroactive_triage_decision_persists_to_the_same_session_row(tab):
    """UI-27's decide_correction()/_persist_correction_decisions() are the
    live-session code path — opening the identical window from History and
    deciding a correction there must write to the same `corrections` column,
    which is what makes a decision "sync" whether made live or after the
    fact (the spec's real requirement, not a separate history-mode store)."""
    correction = {"original": "he go", "corrected": "he goes", "category": "verb_tense"}
    sid = _insert_analyzed_session(corrections=[correction])
    tab.refresh()
    tab.frame.update()

    # Constructed the same way History's own _view_feedback() constructs it
    # (same class, same session/analysis shape) — proving the sync claim
    # doesn't require actually clicking the button, just the same code path.
    from app.ui.feedback_window import FeedbackWindow
    from app.analysis import correction_triage as ctriage
    from app.db.queries import get_session
    session = get_session(sid)
    analysis = json.loads(session["raw_claude_response"])
    fb = FeedbackWindow(tab.frame, session=session, analysis=analysis)
    key = ctriage.decision_key(correction)
    assert fb._correction_decisions[key] == ctriage.PENDING

    fb._decide_correction(correction, ctriage.ACCEPTED)

    reloaded = get_session(sid)
    saved_corrections = json.loads(reloaded["corrections"])
    saved = next(c for c in saved_corrections if ctriage.decision_key(c) == key)
    assert saved["decision"] == ctriage.ACCEPTED


def test_retry_analysis_opens_feedback_window_too(tab, monkeypatch):
    from app.db.queries import set_setting
    set_setting("feedback_backend", "demo")
    sid = _insert_analyzed_session()
    # Force it back to unanalyzed so Retry is the path under test.
    from app.db.queries import get_connection
    conn = get_connection()
    conn.execute("UPDATE sessions SET raw_claude_response=NULL WHERE id=?", (sid,))
    conn.commit()
    conn.close()
    tab.refresh()
    tab.frame.update()
    tab._tree.selection_set(str(sid))
    tab._on_select()

    import app.ui.feedback_window as fw
    opened = []
    monkeypatch.setattr(fw, "FeedbackWindow", lambda *a, **kw: opened.append(True))

    def check():
        assert opened, "Retry Analysis should open the same FeedbackWindow class"
        tab.frame.winfo_toplevel().quit()

    tab.frame.winfo_toplevel().after(6000, check)
    tab._retry_analysis()
    tab.frame.winfo_toplevel().mainloop()
