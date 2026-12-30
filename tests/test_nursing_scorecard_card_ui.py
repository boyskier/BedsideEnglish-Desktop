"""The nursing scorecard card (Android NursingScorecardCard.kt) and its place in
the feedback window — right after a session and reopened from History."""
from __future__ import annotations

import json
import tkinter as tk
from tkinter import ttk

import pytest

OET_CASE = {
    "id": "nursing_oet_demo",
    "session_mode": "nursing",
    "nursing_task": "OET role-play",
    "counterpart": "patient",
    "eval_template": "nursing_oet_roleplay",
    "station_minutes": 5,
    "team_brief": {
        "case_type": "oet_roleplay",
        "title": "Inhaler technique",
        "must_include": [
            "Find out how the patient uses the inhaler now.",
            "Explain the correct inhaler technique step by step.",
            "Check the patient understood with teach-back.",
        ],
    },
}

OET_ASSESSMENT = {
    "criteria": {
        "intelligibility": {"band": 5, "evidence": "Clear throughout."},
        "fluency": {"band": 4, "evidence": "A few restarts."},
        "appropriateness": {"band": 5, "evidence": ""},
        "grammar_expression": {"band": 4, "evidence": "Article slips."},
        "relationship_building": {"band": 2, "evidence": ""},
        "patient_perspective": {"band": 1, "evidence": "Did not ask about worries."},
        "providing_structure": {"band": 2, "evidence": ""},
        "information_gathering": {"band": 2, "evidence": ""},
        "information_giving": {"band": 2, "evidence": ""},
    },
    "task_items": [
        {"item": "Find out how the patient uses the inhaler now.", "status": "done",
         "evidence": "Asked to demonstrate."},
        {"item": "Explain the correct inhaler technique step by step.", "status": "partial",
         "evidence": "Skipped the breath-hold step."},
        {"item": "Check the patient understood with teach-back.", "status": "missed",
         "evidence": "No teach-back."},
    ],
    "safety_flags": [
        {"issue": "Told the patient to double the dose.", "severity": "major",
         "quote": "just take two more puffs"},
    ],
    "line_upgrades": [
        {"original": "You do it wrong.", "better": "Let me show you a small change that helps.",
         "why": "Corrects without blaming."},
    ],
}

RUBRIC_CASE = {
    "id": "nursing_handover_demo",
    "session_mode": "nursing",
    "nursing_task": "Handover & escalation",
    "counterpart": "physician",
    "urgency": "urgent",
    "eval_template": "nursing_sbar_escalation",
    "team_brief": {"case_type": "patient_case", "title": "Escalation",
                   "must_include": ["State the blood pressure trend.", "Ask for a review now."]},
}

LEARNER_TURN = (
    "Hello, my name is Min and I am the nurse looking after you today. Can you show me how you "
    "use your inhaler at home, and tell me what worries you most about it? I will explain each "
    "step slowly, and then I would like you to show me so I can check I explained it clearly. "
    "First shake the inhaler, then breathe out fully, then press and breathe in slowly."
)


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
    monkeypatch.setattr(config, "NURSING_TRACK_ENABLED", True)
    init_db()
    reset_for_tests("en")
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


def _labels(widget) -> list[str]:
    found = []
    if isinstance(widget, tk.Label):
        text = widget.cget("text")
        if text:
            found.append(str(text))
    for child in widget.winfo_children():
        found.extend(_labels(child))
    return found


def _card_data(case=OET_CASE, assessment=OET_ASSESSMENT, learner=LEARNER_TURN) -> dict:
    from app.analysis import nursing_scorecard

    session = {
        "analysis_domain": "clinical",
        "raw_case_json": json.dumps(case),
        "raw_transcript": json.dumps([
            {"role": "user", "text": learner},
            {"role": "patient", "text": "I just puff it quickly."},
        ]),
    }
    analysis = {"nursing_assessment": assessment} if assessment is not None else {}
    return nursing_scorecard.card_for_session(session, analysis)


class TestCardRendering:
    def test_non_nursing_card_draws_nothing(self, tk_root):
        from app.ui.nursing_scorecard_card import render_nursing_scorecard

        assert render_nursing_scorecard(tk_root, {}) is None
        assert render_nursing_scorecard(tk_root, None) is None

    def test_oet_card_sections_follow_android_order_and_copy(self, tk_root):
        from app.ui.nursing_scorecard_card import OET_DISCLAIMER, render_nursing_scorecard

        data = _card_data()
        card = render_nursing_scorecard(tk_root, data)
        assert card is not None
        labels = _labels(card)

        # Verdict banner: grade, scaled estimate, raw total, headline, weakest criteria.
        oet = data["oet"]
        assert labels[0] == f"OET grade {oet['grade']}"
        assert labels[1] == f"≈ {oet['scaled']} / 500"
        assert labels[2] == f"Criteria total {oet['raw']}/{oet['raw_max']}"
        assert labels[3] == data["verdict"]["headline"]
        assert labels[4] == "Focus next: " + ", ".join(oet["weakest"])
        assert "Understanding the patient's perspective" in labels[4]

        # Section order is the Kotlin composable's.
        tasks_title = f"Your brief's tasks · {round(data['task_completion'] * 100)}%"
        passed = sum(1 for c in data["checks"] if c["passed"])
        checks_title = f"Nurse communication checks · {passed}/{len(data['checks'])}"
        expected = ["Safety", "OET criteria", tasks_title, checks_title]
        if data["jargon"]:
            expected.append("Plain-language swaps")
        expected.append("Say it better")
        assert card.section_titles == expected

        # Criteria: split into the two OET groups, score/max per row.
        assert labels.index("Linguistic (0–6)") < labels.index("Clinical communication (0–3)")
        assert "5/6" in labels and "1/3" in labels
        assert labels.index("Intelligibility") < labels.index("Relationship-building")
        assert "Why?" in labels  # evidence is behind a disclosure, not shown up front
        assert "Clear throughout." not in labels

        # Safety flag with its quote.
        assert "Told the patient to double the dose." in labels
        assert "“just take two more puffs”" in labels

        # Tasks: evidence only for tasks that were not done.
        assert "Skipped the breath-hold step." in labels
        assert "No teach-back." in labels
        assert "Asked to demonstrate." not in labels

        # Deterministic checks, with a tip only on a failed check.
        assert "Detected from your words alone — evidence the behaviour happened, not a grade." in labels
        failed = [c for c in data["checks"] if not c["passed"] and c["tip"]]
        for check in failed:
            assert f"Try: {check['tip']}" in labels
        for check in (c for c in data["checks"] if c["passed"]):
            assert f"Try: {check['tip']}" not in labels
        assert any(label.startswith("Your share of the talk · ") for label in labels)

        # Line upgrade and the OET disclaimer last.
        assert "“You do it wrong.”" in labels
        assert "→ Let me show you a small change that helps." in labels
        assert "Corrects without blaming." in labels
        assert labels[-1] == OET_DISCLAIMER

    def test_why_reveals_the_evidence(self, tk_root):
        from app.ui.nursing_scorecard_card import render_nursing_scorecard

        card = render_nursing_scorecard(tk_root, _card_data())

        def find_why(widget):
            for child in widget.winfo_children():
                if isinstance(child, tk.Label) and child.cget("text") == "Why?":
                    return child
                found = find_why(child)
                if found is not None:
                    return found
            return None

        why = find_why(card)
        assert why is not None
        why.reveal()
        assert "Clear throughout." in _labels(card)

    def test_rubric_card_has_no_oet_parts(self, tk_root):
        from app.ui.nursing_scorecard_card import OET_DISCLAIMER, render_nursing_scorecard

        assessment = {
            "criteria": {"sbar_completeness": {"score": 82, "evidence": "All four parts."},
                         "clinical_urgency": {"score": 64, "evidence": ""}},
            "task_items": [{"item": "State the blood pressure trend.", "status": "done"},
                           {"item": "Ask for a review now.", "status": "done"}],
        }
        data = _card_data(RUBRIC_CASE, assessment)
        card = render_nursing_scorecard(tk_root, data)
        labels = _labels(card)
        assert "oet" not in data
        assert labels[0] in ("Ready", "Nearly there", "Not yet")
        assert labels[1] == data["verdict"]["headline"]
        assert card.section_titles[0] == "Nursing rubric"
        assert "82/100" in labels and "64/100" in labels
        assert "Linguistic (0–6)" not in labels
        assert OET_DISCLAIMER not in labels
        assert "Your brief's tasks · 100%" in card.section_titles

    def test_card_degrades_without_a_model_assessment(self, tk_root):
        """An older session, or a provider that ignored the request: the brief's
        tasks (status unknown) and the deterministic checks still render."""
        from app.ui.nursing_scorecard_card import render_nursing_scorecard

        data = _card_data(assessment=None)
        card = render_nursing_scorecard(tk_root, data)
        labels = _labels(card)
        assert "OET criteria" not in card.section_titles
        assert card.section_titles[0] == "Your brief's tasks"
        for task in OET_CASE["team_brief"]["must_include"]:
            assert task in labels

    def test_too_short_session_says_so(self, tk_root):
        from app.ui.nursing_scorecard_card import render_nursing_scorecard

        data = _card_data(RUBRIC_CASE, {"criteria": {"sbar_completeness": {"score": 90}}},
                          learner="Hello doctor.")
        labels = _labels(render_nursing_scorecard(tk_root, data))
        assert labels[0] == "Too short to judge"

    def test_korean_copy(self, tk_root):
        from app.i18n import reset_for_tests
        from app.ui.nursing_scorecard_card import render_nursing_scorecard

        reset_for_tests("ko")
        try:
            card = render_nursing_scorecard(tk_root, _card_data())
            assert card.section_titles[0] == "안전"
            assert card.section_titles[1] == "OET 채점 기준"
            assert _labels(card)[0].startswith("OET 등급 ")
        finally:
            reset_for_tests("en")


# ── inside the feedback window ──────────────────────────────────────────────

def _stored_nursing_session(case=OET_CASE, assessment=OET_ASSESSMENT) -> tuple[dict, dict]:
    from app.db import queries

    eval_data = {"name": "OET-style Nursing Speaking Role-play",
                 "metrics": {"fluency": {"label": "Fluency"}, "grammar": {"label": "Grammar"}}}
    session_id = queries.create_session(
        mode="nursing", case_name=case["team_brief"]["title"], case_id=case["id"],
        eval_template=eval_data["name"], voice_backend="mock",
        raw_case_json=case, raw_eval_json=eval_data)
    for index, (role, text) in enumerate(
            (("user", LEARNER_TURN), ("patient", "I just puff it quickly.")), start=1):
        queries.append_turn(session_id, {"role": role, "text": text, "turn_index": index})
    analysis = {
        "overall_scores": {"grammar": 72.0, "medical_accuracy": 80.0, "clinical_reasoning": 68.0,
                           "professionalism": 76.0, "communication_fluency": 70.0},
        "summary_feedback": "Clear structure; add teach-back.",
        "corrections": [], "anki_cards": [], "checklist_results": [],
        "nursing_assessment": assessment,
    }
    queries.finalize_session(session_id, 240, analysis)
    return queries.get_session(session_id), analysis


class TestFeedbackWindow:
    def _open(self, root, session, analysis):
        from app.ui.feedback_window import FeedbackWindow

        window = FeedbackWindow(root, session=session, analysis=analysis)
        root.update_idletasks()
        return window

    def test_live_finish_shows_the_card_above_the_summary(self, tk_root):
        session, analysis = _stored_nursing_session()
        window = self._open(tk_root, session, analysis)
        try:
            card = window._nursing_card_widget
            assert card is not None and card.winfo_manager() == "pack"
            assert card.section_titles[:2] == ["Safety", "OET criteria"]
            overview = window._accordion_cards[window._fl.FeedbackSection.OVERVIEW].body
            labels = _labels(overview)
            # Card first, then the scores — relabelled for nursing.
            assert labels[0].startswith("OET grade ")
            assert window._score_group_headings == [
                "How you communicated in English", "How you did the nursing task"]
            assert window._score_labels == {
                "grammar": "Grammar & Expression",
                "communication_fluency": "Fluency",
                "professionalism": "Rapport & Professionalism",
                "medical_accuracy": "Accuracy of what you conveyed",
                "clinical_reasoning": "Nursing judgement & structure",
            }
            assert "Clinical Reasoning" not in labels and "Medical Accuracy" not in labels
        finally:
            window.win.destroy()

    def test_history_reopen_renders_the_identical_card(self, tk_root):
        from app.db import queries
        from app.ui.history_tab import HistoryTab

        session, analysis = _stored_nursing_session()
        live = self._open(tk_root, session, analysis)
        live_labels = _labels(live._nursing_card_widget)
        live_card = live._nursing_card
        live.win.destroy()

        opened = []
        import app.ui.feedback_window as feedback_module
        original = feedback_module.FeedbackWindow

        class _Capture(original):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                opened.append(self)

        feedback_module.FeedbackWindow = _Capture
        try:
            history = HistoryTab(ttk.Notebook(tk_root))
            history._tree.selection_set(str(session["id"]))
            history._on_select()
            history._view_feedback()
            tk_root.update_idletasks()
        finally:
            feedback_module.FeedbackWindow = original
        assert len(opened) == 1
        reopened = opened[0]
        try:
            assert reopened._nursing_card == live_card
            assert _labels(reopened._nursing_card_widget) == live_labels
            assert reopened._score_labels["clinical_reasoning"] == "Nursing judgement & structure"
        finally:
            reopened.win.destroy()

        # And from the bare row alone (what the picker's progress uses).
        from app.analysis import nursing_scorecard
        assert nursing_scorecard.card_for_session(queries.get_session(session["id"])) == live_card

    def test_non_nursing_session_keeps_the_physician_labels_and_no_card(self, tk_root):
        from app.db import queries

        session_id = queries.create_session(
            mode="encounter", case_name="Chest pain", case_id="cardio_001", eval_template=None,
            voice_backend="mock", raw_case_json={"id": "cardio_001"}, raw_eval_json=None)
        analysis = {"overall_scores": {"grammar": 70.0, "clinical_reasoning": 60.0},
                    "summary_feedback": "ok", "corrections": []}
        queries.finalize_session(session_id, 60, analysis)
        window = self._open(tk_root, queries.get_session(session_id), analysis)
        try:
            assert window._nursing_card == {}
            assert window._nursing_card_widget is None
            assert window._score_group_headings == []
            assert window._score_labels == {"grammar": "Grammar",
                                            "clinical_reasoning": "Clinical Reasoning"}
        finally:
            window.win.destroy()

    def test_locked_evaluation_draws_no_card(self, tk_root):
        session, analysis = _stored_nursing_session()
        locked = dict(analysis, evaluation_locked=True)
        window = self._open(tk_root, session, locked)
        try:
            assert window._nursing_card == {}
            assert window._nursing_card_widget is None
        finally:
            window.win.destroy()


def test_dev_mode_mock_answers_the_nursing_contract():
    """--dev must exercise the card: the mock analysis carries one status per
    brief task and a full set of criteria for the case's framework."""
    from app.analysis import nursing_scorecard
    from app.analysis.feedback_engine import MockAnalysisEngine

    oet = MockAnalysisEngine._mock_nursing_assessment(OET_CASE, {})
    assert set(oet["criteria"]) == {key for key, _ in
                                    nursing_scorecard.OET_LINGUISTIC + nursing_scorecard.OET_CLINICAL}
    assert [item["item"] for item in oet["task_items"]] == OET_CASE["team_brief"]["must_include"]
    card = nursing_scorecard.build(OET_CASE, {"nursing_assessment": oet}, [("user", LEARNER_TURN)])
    assert card.oet is not None

    rubric = MockAnalysisEngine._mock_nursing_assessment(
        RUBRIC_CASE, {"metrics": {"sbar_completeness": {}, "clinical_urgency": {}}})
    assert set(rubric["criteria"]) == {"sbar_completeness", "clinical_urgency"}
