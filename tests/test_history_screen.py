"""UI-19 completion gate: unanalyzed-session detection + Retry Analysis,
the HistoryFilterBar mode chips, SessionComparisonSummary's attempt
numbering, and the ScoreTrendChart delta label."""
import json
import tkinter as tk

import pytest
from tkinter import ttk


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
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "history_test.db"))
    from app.db.database import init_db
    init_db()


def _insert_session(mode="encounter", case_id=None, analyzed=True, days_ago=0,
                     grammar=7.0, patient_name="Mr Test"):
    from app.db.queries import get_connection
    conn = get_connection()
    raw_claude = (
        json.dumps({"overall_scores": {"grammar": grammar}}) if analyzed else None
    )
    conn.execute(
        """INSERT INTO sessions (mode, case_name, case_id, eval_template, raw_case_json,
           raw_transcript, raw_claude_response, grammar_score, medical_accuracy_score,
           clinical_reasoning_score, professionalism_score, fluency_score,
           analysis_domain, created_at, voice_backend, duration_seconds)
           VALUES (?, ?, ?, 'history_taking', ?, ?, ?, ?, ?, ?, ?, ?, 'clinical',
           datetime('now', ?), 'demo', 42)""",
        (mode, case_id or "case", case_id,
         json.dumps({"patient_name": patient_name}),
         json.dumps([{"role": "student", "text": "hello"}]),
         raw_claude,
         grammar if analyzed else None, grammar if analyzed else None,
         grammar if analyzed else None, grammar if analyzed else None,
         grammar if analyzed else None,
         f"-{days_ago} days"),
    )
    conn.commit()
    session_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    conn.close()
    return session_id


@pytest.fixture()
def tab(tk_root, tmp_db):
    nb = ttk.Notebook(tk_root)
    from app.ui.history_tab import HistoryTab
    t = HistoryTab(nb)
    nb.add(t.frame, text="History")
    tk_root.update()
    yield t


# ── Unanalyzed detection + Retry ────────────────────────────────────────────

class TestUnanalyzedSessions:
    def test_is_unanalyzed_true_for_null_response(self):
        from app.analysis.retry_analysis import is_unanalyzed
        assert is_unanalyzed({"raw_claude_response": None}) is True
        assert is_unanalyzed({"raw_claude_response": ""}) is True

    def test_is_unanalyzed_false_once_scored(self):
        from app.analysis.retry_analysis import is_unanalyzed
        assert is_unanalyzed({"raw_claude_response": '{"overall_scores": {}}'}) is False

    def test_unanalyzed_row_gets_the_tag_and_badge(self, tab):
        sid = _insert_session(analyzed=False)
        tab.refresh()
        tab.frame.update()
        assert tab._tree.item(str(sid), "tags") == ("unanalyzed",)
        assert "Unanalyzed" in tab._tree.item(str(sid), "values")[3]

    def test_analyzed_row_has_no_unanalyzed_tag(self, tab):
        sid = _insert_session(analyzed=True, grammar=8.0)
        tab.refresh()
        tab.frame.update()
        assert tab._tree.item(str(sid), "tags") in ((), "")

    def test_retry_analysis_backend_persists_a_scored_result(self, tmp_db):
        from app.db.queries import set_setting, get_session
        set_setting("feedback_backend", "demo")
        sid = _insert_session(analyzed=False)

        from app.analysis.retry_analysis import retry_session_analysis, is_unanalyzed
        result = retry_session_analysis(sid)

        assert result
        row = get_session(sid)
        assert is_unanalyzed(row) is False

    def test_retry_button_on_already_analyzed_session_shows_info_not_a_retry(self, tab, monkeypatch):
        sid = _insert_session(analyzed=True, grammar=9.0)
        tab.refresh()
        tab.frame.update()
        tab._tree.selection_set(str(sid))
        tab._on_select()

        called = []
        monkeypatch.setattr(
            "app.ui.history_tab.messagebox.showinfo",
            lambda *a, **kw: called.append(a))
        tab._retry_analysis()
        assert called  # info box shown, not a retry dialog
        assert not [w for w in tab.frame.winfo_children() if isinstance(w, tk.Toplevel)]


# ── HistoryFilterBar mode chips ─────────────────────────────────────────────

class TestModeFilter:
    def test_filtering_by_team_communication_excludes_other_modes(self, tab):
        _insert_session(mode="encounter")
        _insert_session(mode="team_communication")
        tab.refresh()
        tab.frame.update()

        label = next(l for l, k in tab._mode_label_to_key.items()
                     if k == "team_communication")
        tab._mode_var.set(label)
        tab._apply_filter()
        assert len(tab._displayed_sessions) == 1
        assert tab._displayed_sessions[0]["mode"] == "team_communication"

    def test_all_ten_spec_modes_minus_presentation_are_selectable(self, tab):
        # Presentation has no distinct desktop `mode` (folded into Encounter
        # — see history_tab.py's _MODE_FILTER_LABELS comment).
        expected = {"encounter", "follow_up", "team_communication", "exam",
                    "survival", "interview", "teachback", "lounge", "custom"}
        # Android's Nursing chip is offered only while the Nursing track is
        # enabled (tests/test_nursing_tab_ui.py covers both states).
        from app.analysis import nursing_track
        if nursing_track.is_enabled():
            expected.add("nursing")
        assert set(tab._mode_label_to_key.values()) == expected

    def test_clear_filter_resets_to_all(self, tab):
        _insert_session(mode="lounge")
        tab.refresh()
        label = next(l for l, k in tab._mode_label_to_key.items() if k == "lounge")
        tab._mode_var.set(label)
        tab._apply_filter()
        tab._clear_filter()
        assert tab._mode_var.get() == tab._mode_all_label


# ── SessionComparisonSummary ────────────────────────────────────────────────

class TestSessionComparison:
    def test_no_case_id_shows_nothing(self, tab):
        sid = _insert_session(case_id=None, analyzed=True)
        tab.refresh()
        tab.frame.update()
        session = next(s for s in tab._displayed_sessions if s["id"] == sid)
        session["case_id"] = None
        tab._show_comparison(session)
        assert tab._compare_var.get() == ""

    def test_single_attempt_has_no_prior_and_no_attempt_label(self, tab):
        _insert_session(case_id="cardio_001", days_ago=0, grammar=7.0)
        tab.refresh()
        tab.frame.update()
        session = tab._displayed_sessions[0]
        tab._show_comparison(session)
        assert "No prior" in tab._compare_var.get()
        assert "Attempt" not in tab._compare_var.get()

    def test_third_attempt_shows_attempt_number_and_deltas(self, tab):
        _insert_session(case_id="cardio_001", days_ago=3, grammar=5.0)
        _insert_session(case_id="cardio_001", days_ago=2, grammar=6.0)
        _insert_session(case_id="cardio_001", days_ago=0, grammar=8.0)
        tab.refresh()
        tab.frame.update()
        newest = max(tab._displayed_sessions, key=lambda s: s["created_at"])
        tab._show_comparison(newest)
        text = tab._compare_var.get()
        assert "Attempt 3 of 3" in text
        assert "▲2.0" in text


# ── ScoreTrendChart delta ────────────────────────────────────────────────────

class TestScoreTrendDelta:
    def test_chart_builds_without_error_for_improving_scores(self, tab):
        _insert_session(case_id="c1", days_ago=3, grammar=4.0)
        _insert_session(case_id="c1", days_ago=2, grammar=6.0)
        _insert_session(case_id="c1", days_ago=1, grammar=8.0)
        tab.refresh()
        tab.activate()  # builds the matplotlib chart lazily, like the real tab switch
        if not tab._chart_available:
            pytest.skip("matplotlib not available in this environment")
        tab.frame.update()  # must not raise
