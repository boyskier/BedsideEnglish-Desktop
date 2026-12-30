"""UI-level quirk fixes ported from Android commits 8d2af47a ("Fix Android
quirks found while writing the PWA UX specs") and 2c391462 ("Fix live-session
and practice quirks found while writing the PWA specs").

One regression test per hunk that had a desktop counterpart with the same
bug. The engine-level halves of those commits (``displayed_level`` and the
Open Book mic hold) are covered in ``test_android_sync_2026_10_engine.py``; the
guide-language and guide-search fixes sit with the other Help Wiki tests in
``test_help_wiki_window.py``.
"""
from __future__ import annotations

import json
import os
import tkinter as tk
from tkinter import ttk

import pytest


@pytest.fixture
def tk_root(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()

    import config
    from app.db.database import init_db
    from app.i18n import reset_for_tests

    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    init_db()
    reset_for_tests("en")
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


def _insert_everyday_row(*, raw_response, grammar, accuracy, reasoning, professionalism, fluency,
                         transcript=None, learner_turns=0) -> int:
    from app.db.queries import get_connection

    conn = get_connection()
    conn.execute(
        """INSERT INTO sessions (mode, case_name, case_id, raw_case_json, raw_transcript,
               raw_claude_response, grammar_score, medical_accuracy_score,
               clinical_reasoning_score, professionalism_score, fluency_score,
               analysis_domain, created_at, voice_backend, duration_seconds, learner_turn_count)
           VALUES ('survival', 'Coffee order', 'survival_x', '{}', ?, ?, ?, ?, ?, ?, ?,
                   'everyday', datetime('now'), 'mock', 60, ?)""",
        (json.dumps(transcript or []), raw_response, grammar, accuracy, reasoning,
         professionalism, fluency, learner_turns),
    )
    conn.commit()
    session_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    conn.close()
    return session_id


# ── 8d2af47a · HistoryScreen.averageSessionScore ────────────────────────────

class TestHistoryEverydayAverage:
    def test_everyday_row_without_a_stored_response_averages_four_columns(self, tk_root):
        """Everyday rows mirror fluency into the professionalism column, so only
        four columns count. (60 + 70 + 80 + 90) / 4 = 75 — averaging all five
        would count fluency twice and give 78."""
        from app.db import queries
        from app.ui.history_tab import HistoryTab

        session_id = _insert_everyday_row(
            raw_response="", grammar=60, accuracy=70, reasoning=80, professionalism=90, fluency=90)
        tab = HistoryTab(ttk.Notebook(tk_root))
        assert tab._avg_score(queries.get_session(session_id)) == pytest.approx(75.0)

    def test_everyday_row_with_a_stored_response_still_uses_its_four_skills(self, tk_root):
        from app.db import queries
        from app.ui.history_tab import HistoryTab

        response = json.dumps({"overall_scores": {
            "naturalness": 50, "interaction": 60, "comprehension_repair": 70, "fluency": 80}})
        session_id = _insert_everyday_row(
            raw_response=response, grammar=1, accuracy=1, reasoning=1, professionalism=1, fluency=1)
        tab = HistoryTab(ttk.Notebook(tk_root))
        assert tab._avg_score(queries.get_session(session_id)) == pytest.approx(65.0)

    def test_clinical_row_still_averages_five_columns(self, tk_root):
        from app.ui.history_tab import HistoryTab

        tab = HistoryTab(ttk.Notebook(tk_root))
        row = {"analysis_domain": "clinical", "mode": "encounter", "grammar_score": 60,
               "medical_accuracy_score": 70, "clinical_reasoning_score": 80,
               "professionalism_score": 90, "fluency_score": 100}
        assert tab._avg_score(row) == pytest.approx(80.0)


# ── 8d2af47a · HistoryScreen "Retry analysis" only with learner speech ──────

class TestRetryNeedsLearnerSpeech:
    def test_has_learner_speech(self):
        from app.analysis.retry_analysis import has_learner_speech

        assert has_learner_speech({"learner_turn_count": 2, "raw_transcript": "[]"})
        assert has_learner_speech({"learner_turn_count": 0, "raw_transcript": json.dumps(
            [{"role": "patient", "text": "Hello"}, {"role": "user", "text": "Hi there"}])})
        assert not has_learner_speech({"learner_turn_count": 0, "raw_transcript": json.dumps(
            [{"role": "patient", "text": "Hello"}, {"role": "user", "text": "   "}])})
        assert not has_learner_speech({"raw_transcript": "[]"})
        assert not has_learner_speech({"raw_transcript": None})
        assert not has_learner_speech({"raw_transcript": "not json"})

    def test_history_does_not_retry_a_session_with_nothing_said(self, tk_root, monkeypatch):
        import app.analysis.retry_analysis as retry_module
        from app.ui import history_tab as history_module
        from app.ui.history_tab import HistoryTab

        silent = _insert_everyday_row(
            raw_response=None, grammar=None, accuracy=None, reasoning=None,
            professionalism=None, fluency=None,
            transcript=[{"role": "patient", "text": "Hi, what can I get you?"}])
        retried, shown = [], []
        monkeypatch.setattr(retry_module, "retry_session_analysis",
                            lambda session_id: retried.append(session_id) or {})
        monkeypatch.setattr(history_module.messagebox, "showinfo",
                            lambda title, message, **_k: shown.append(message))

        tab = HistoryTab(ttk.Notebook(tk_root))
        tab._tree.selection_set(str(silent))
        tab._on_select()
        tab._retry_analysis()
        tk_root.update()

        assert retried == []
        assert shown == ["This session has nothing you said in it, so there is nothing to score."]
        assert not [w for w in tab.frame.winfo_children() if isinstance(w, tk.Toplevel)]


# ── 8d2af47a · MainViewModel correction decisions are idempotent ────────────

def test_deciding_the_same_correction_twice_is_a_no_op(monkeypatch):
    from app.analysis import correction_triage as ctriage
    from app.ui.feedback_window import FeedbackWindow

    remembered, refreshed = [], []
    monkeypatch.setattr(ctriage, "remember_correction_decision",
                        lambda correction, decision: remembered.append(decision))

    correction = {"original": "I want this one.", "corrected": "I'll take this one, thanks."}
    window = FeedbackWindow.__new__(FeedbackWindow)
    window.analysis = {}
    window.session = {}
    window._ctriage = ctriage
    window._correction_decisions = {}
    window._persist_correction_decisions = lambda: None
    window._refresh_fix_corrections = lambda: refreshed.append(1)
    window._remove_correction_from_srs = lambda _c: None

    window._decide_correction(correction, ctriage.NOT_ERROR)
    window._decide_correction(correction, ctriage.NOT_ERROR)   # the double click
    assert remembered == [ctriage.NOT_ERROR]
    assert refreshed == [1]
    assert window._correction_decisions[ctriage.decision_key(correction)] == ctriage.NOT_ERROR


# ── 8d2af47a · en.json coach.feedback_explainer ─────────────────────────────

def test_feedback_explainer_copy_no_longer_promises_a_zero_to_ten_scale():
    import app.i18n as i18n

    locales = os.path.join(os.path.dirname(i18n.__file__), "locales")
    for name in os.listdir(locales):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(locales, name), encoding="utf-8") as handle:
            text = json.load(handle).get("coach.feedback_explainer", "")
        assert "0–10 " not in text and "0–10," not in text and "0–10으" not in text, name
        assert "five skills" not in text, name


# ── 2c391462 · MainActivity TurnStateBadge(partnerIsPatient) ────────────────

class TestPartnerSpeakingBadge:
    @pytest.mark.parametrize("mode", [
        "interview", "teachback", "survival", "listening", "lounge",
        "presentation", "team_communication", "nursing"])
    def test_non_patient_modes_say_partner(self, mode):
        from app.analysis import turn_state

        badge = turn_state.badge_for(turn_state.PATIENT_SPEAKING, mode)
        assert (badge.text_key, badge.text_default) == (
            "turnstate.partner_speaking", "Partner speaking")
        assert badge.color == turn_state.BADGES[turn_state.PATIENT_SPEAKING].color

    @pytest.mark.parametrize("mode", ["encounter", "exam", "follow_up", "custom", ""])
    def test_patient_modes_and_other_states_are_unchanged(self, mode):
        from app.analysis import turn_state

        assert turn_state.badge_for(turn_state.PATIENT_SPEAKING, mode) is turn_state.BADGES[
            turn_state.PATIENT_SPEAKING]
        for state in turn_state.ALL_STATES:
            if state != turn_state.PATIENT_SPEAKING:
                assert turn_state.badge_for(state, "lounge") is turn_state.BADGES[state]

    def test_session_badge_uses_the_mode(self, tk_root):
        from app.ui.lounge_tab import LoungeTab
        from app.ui.team_communication_tab import TeamCommunicationTab

        lounge = LoungeTab(ttk.Notebook(tk_root), dev_mode=True)
        lounge._running = True
        lounge._mic_state = "speaking"
        lounge._refresh_turn_badge()
        assert "Partner speaking" in str(lounge._turn_badge_label.cget("text"))
        lounge._running = False

        from app.ui.encounter_tab import EncounterTab
        encounter = EncounterTab(ttk.Notebook(tk_root), dev_mode=True)
        encounter._running = True
        encounter._mic_state = "speaking"
        encounter._refresh_turn_badge()
        assert "Patient speaking" in str(encounter._turn_badge_label.cget("text"))
        encounter._running = False
        assert TeamCommunicationTab.__mro__  # imported: shares the same base behaviour

    def test_lounge_transcript_labels_the_partner_not_a_patient(self, tk_root):
        from app.ui.lounge_tab import LoungeTab

        lounge = LoungeTab(ttk.Notebook(tk_root), dev_mode=True)
        assert lounge._transcript_role_label("patient") == "PARTNER"
        assert lounge._transcript_role_label("user") == "USER"


# ── related desktop fixes made while porting ────────────────────────────────

def test_mock_analysis_reads_an_unrated_dimension_as_the_slider_default():
    """Scores are 0-100 (LOG-32); an unrated dimension is the slider's 50, as on
    Android (`values[key] ?: 50f`) — not the old 0-10 scale's 5."""
    from app.analysis import score_scale
    from app.analysis.feedback_engine import MockAnalysisEngine

    result = MockAnalysisEngine.run(
        [{"role": "user", "text": "hello"}], {"id": "x"}, {}, self_scores={"grammar": 60.0})
    scores = result["overall_scores"]
    assert result["self_assessment_delta"]["grammar"] == scores["grammar"] - 60.0
    assert result["self_assessment_delta"]["medical_accuracy"] == (
        scores["medical_accuracy"] - score_scale.SELF_ASSESSMENT_DEFAULT)


def test_everyday_home_scrolls_instead_of_clipping_its_cards(tk_root):
    from app.ui.everyday_dashboard_tab import EverydayDashboardTab
    from app.ui.widgets import ScrollableFrame

    tab = EverydayDashboardTab(ttk.Notebook(tk_root))
    assert isinstance(tab._scroll, ScrollableFrame)
    assert tab._scroll.winfo_manager() == "pack"
    tab.refresh()  # the stat tiles still resolve inside the scrolling body
