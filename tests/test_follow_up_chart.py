"""UI-09 completion gate (docs/parity/specs/UI-09.md): the sticky
practice_focus flag, the shared chart card renderer, the English plan card,
the mid-session sheet, the follow-up patient persona prompt, and the tab's
briefing → session hand-off."""
import tkinter as tk

import pytest

from app.analysis.follow_up_flow import (
    CLINICAL_AND_ENGLISH_FOCUS, ENGLISH_SPEAKING_FOCUS,
    with_follow_up_practice_focus,
)
from app.analysis.prompt_builder import build_follow_up_patient_prompt

SAMPLE_CASE = {
    "id": "followup_chronic_001",
    "patient_name": "Mr. Arjun Patel",
    "age": 34,
    "gender": "male",
    "follow_up_type": "chronic_disease",
    "follow_up_reason": "Three-month chronic asthma follow-up",
    "visit_title": "Routine asthma control review",
    "clinician_brief": {
        "prior_note": "Asthma was partly controlled three months ago.",
        "active_problems": ["Moderate persistent asthma"],
        "current_medications": ["Budesonide-formoterol 160/4.5"],
        "previous_plan": ["Use controller consistently"],
        "results_and_observations": ["Prior spirometry: reversible obstruction"],
        "today_tasks": ["Assess symptom control"],
    },
    "patient_private": {
        "interval_history": "Daytime symptoms improved to about once weekly.",
        "adherence": "Often forgets the evening dose.",
    },
    "follow_up_hints": [
        {"objective": "assess_control", "category": "Interval change",
         "question": "How often are symptoms affecting you?"},
        {"objective": "safety", "category": "Safety",
         "question": "Any severe attacks since the last visit?"},
    ],
}


class TestWithFollowUpPracticeFocus:
    def test_sample_questions_opened_sets_english_speaking_focus(self):
        stamped = with_follow_up_practice_focus(SAMPLE_CASE, True)
        assert stamped["practice_focus"] == ENGLISH_SPEAKING_FOCUS
        assert stamped["practice_aids"]["follow_up_english_focus"] is True

    def test_case_notes_only_sets_clinical_and_english_focus(self):
        stamped = with_follow_up_practice_focus(SAMPLE_CASE, False)
        assert stamped["practice_focus"] == CLINICAL_AND_ENGLISH_FOCUS
        assert stamped["practice_aids"]["follow_up_english_focus"] is False

    def test_does_not_mutate_the_original_case_dict(self):
        original = dict(SAMPLE_CASE)
        with_follow_up_practice_focus(SAMPLE_CASE, True)
        assert "practice_focus" not in SAMPLE_CASE
        assert SAMPLE_CASE == original

    def test_preserves_existing_practice_aids_keys(self):
        case = dict(SAMPLE_CASE, practice_aids={"hints_used": 2})
        stamped = with_follow_up_practice_focus(case, True)
        assert stamped["practice_aids"]["hints_used"] == 2
        assert stamped["practice_aids"]["follow_up_english_focus"] is True


class TestFollowUpPatientPrompt:
    def test_includes_shared_and_private_sections(self):
        prompt = build_follow_up_patient_prompt(SAMPLE_CASE)
        assert "Arjun Patel" in prompt
        assert "PRIOR NOTE: Asthma was partly controlled three months ago." in prompt
        assert "ACTIVE PROBLEMS: Moderate persistent asthma" in prompt
        assert "INTERVAL HISTORY: Daytime symptoms improved to about once weekly." in prompt
        assert "ADHERENCE: Often forgets the evening dose." in prompt

    def test_missing_clinician_brief_or_patient_private_does_not_crash(self):
        case = {"patient_name": "Test Patient"}
        prompt = build_follow_up_patient_prompt(case)
        assert "Not provided. Do not invent details." in prompt

    def test_list_values_join_with_semicolons(self):
        prompt = build_follow_up_patient_prompt(SAMPLE_CASE)
        case2 = dict(SAMPLE_CASE, clinician_brief={
            "active_problems": ["Asthma", "Allergic rhinitis"]})
        prompt2 = build_follow_up_patient_prompt(case2)
        assert "ACTIVE PROBLEMS: Asthma; Allergic rhinitis" in prompt2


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


def _labels(widget) -> list[str]:
    found = []
    if isinstance(widget, tk.Label):
        text = widget.cget("text")
        if text:
            found.append(text)
    for child in widget.winfo_children():
        found.extend(_labels(child))
    return found


class TestRenderFollowUpCards(object):
    def test_all_sections_render_in_order_when_present(self, tk_root):
        from app.ui.follow_up_chart import render_follow_up_cards

        frame = tk.Frame(tk_root)
        render_follow_up_cards(frame, SAMPLE_CASE)
        tk_root.update_idletasks()
        labels = _labels(frame)
        expected_order = [
            "Mr. Arjun Patel",
            "Previous visit note",
            "Active problems",
            "Current medications",
            "Previous plan",
            "Results/observations",
            "Today's tasks",
        ]
        indices = [labels.index(text) for text in expected_order]
        assert indices == sorted(indices), labels

    def test_demographic_line_skips_missing_parts_without_stray_separators(self, tk_root):
        from app.ui.follow_up_chart import render_follow_up_cards

        case = {"patient_name": "Jane Doe", "follow_up_reason": "Diabetes check"}
        frame = tk.Frame(tk_root)
        render_follow_up_cards(frame, case)
        tk_root.update_idletasks()
        labels = _labels(frame)
        assert "Diabetes check" in labels
        assert not any(lbl.strip() in ("·", "· ·", " · ") for lbl in labels)

    def test_empty_sections_are_omitted_entirely(self, tk_root):
        from app.ui.follow_up_chart import render_follow_up_cards

        case = {"patient_name": "Jane Doe",
               "clinician_brief": {"active_problems": ["Only this one"]}}
        frame = tk.Frame(tk_root)
        render_follow_up_cards(frame, case)
        tk_root.update_idletasks()
        labels = _labels(frame)
        assert "Active problems" in labels
        for absent in ("Previous visit note", "Current medications",
                      "Previous plan", "Results/observations", "Today's tasks"):
            assert absent not in labels

    def test_missing_clinician_brief_leaves_only_the_header(self, tk_root):
        from app.ui.follow_up_chart import render_follow_up_cards

        frame = tk.Frame(tk_root)
        render_follow_up_cards(frame, {"patient_name": "Jane Doe"})
        tk_root.update_idletasks()
        assert _labels(frame) == ["Jane Doe"]

    def test_follow_up_type_badge_is_underscore_free_and_uppercase(self, tk_root):
        from app.ui.follow_up_chart import render_follow_up_cards

        frame = tk.Frame(tk_root)
        render_follow_up_cards(frame, SAMPLE_CASE)
        tk_root.update_idletasks()
        assert "CHRONIC DISEASE" in _labels(frame)


class TestEnglishPlanCard:
    def test_numbers_and_categories_render_in_order(self, tk_root):
        from app.ui.follow_up_chart import render_english_plan_card

        frame = tk.Frame(tk_root)
        render_english_plan_card(frame, SAMPLE_CASE)
        tk_root.update_idletasks()
        labels = _labels(frame)
        assert "1. Interval change" in labels
        assert "2. Safety" in labels
        assert labels.index("1. Interval change") < labels.index("2. Safety")

    def test_missing_category_falls_back_to_question_label(self, tk_root):
        from app.ui.follow_up_chart import render_english_plan_card

        case = {"follow_up_hints": [{"question": "What worries you?"}]}
        frame = tk.Frame(tk_root)
        render_english_plan_card(frame, case)
        tk_root.update_idletasks()
        assert "1. Question" in _labels(frame)

    def test_no_hints_renders_nothing(self, tk_root):
        from app.ui.follow_up_chart import render_english_plan_card

        frame = tk.Frame(tk_root)
        render_english_plan_card(frame, {"patient_name": "x"})
        tk_root.update_idletasks()
        assert frame.winfo_children() == []


class TestFollowUpChartSheet:
    def test_english_plan_card_shown_only_when_practice_focus_is_english_speaking(
        self, tk_root,
    ):
        from app.ui.follow_up_chart import show_follow_up_chart_sheet

        case_off = dict(SAMPLE_CASE, practice_focus=CLINICAL_AND_ENGLISH_FOCUS)
        win_off = show_follow_up_chart_sheet(tk_root, case_off)
        tk_root.update_idletasks()
        assert "1. Interval change" not in _labels(win_off)
        win_off.destroy()

        case_on = dict(SAMPLE_CASE, practice_focus=ENGLISH_SPEAKING_FOCUS)
        win_on = show_follow_up_chart_sheet(tk_root, case_on)
        tk_root.update_idletasks()
        assert "1. Interval change" in _labels(win_on)
        win_on.destroy()

    def test_sheet_is_never_modal(self, tk_root):
        from app.ui.follow_up_chart import show_follow_up_chart_sheet

        win = show_follow_up_chart_sheet(tk_root, SAMPLE_CASE)
        tk_root.update_idletasks()
        try:
            assert tk_root.grab_current() != win
        finally:
            win.destroy()

    def test_falls_back_to_empty_cards_without_crashing_on_malformed_case(self, tk_root):
        from app.ui.follow_up_chart import show_follow_up_chart_sheet

        win = show_follow_up_chart_sheet(tk_root, {})
        tk_root.update_idletasks()
        win.destroy()


class TestFollowUpTab:
    def _make_tab(self, tk_root, monkeypatch, tmp_path):
        import config as _config
        monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "fu.db"))
        from app.db.database import init_db
        init_db()
        from tkinter import ttk
        from app.ui.follow_up_tab import FollowUpTab
        nb = ttk.Notebook(tk_root)
        return FollowUpTab(nb, dev_mode=True)

    def test_loads_shipped_follow_up_cases(self, tk_root, monkeypatch, tmp_path):
        tab = self._make_tab(tk_root, monkeypatch, tmp_path)
        assert len(tab._cases) > 0
        assert tab.current_case is not None

    def test_toggle_is_sticky_across_back_and_forth(self, tk_root, monkeypatch, tmp_path):
        tab = self._make_tab(tk_root, monkeypatch, tmp_path)
        assert tab._sample_questions_opened is False

        tab._on_toggle_sample_questions()  # -> sample questions
        assert tab._sample_questions_opened is True
        assert tab._showing_sample_questions is True

        tab._on_toggle_sample_questions()  # -> back to case notes (display only)
        assert tab._showing_sample_questions is False
        assert tab._sample_questions_opened is True  # still sticky

    def test_new_case_selection_resets_the_sticky_flag(self, tk_root, monkeypatch, tmp_path):
        tab = self._make_tab(tk_root, monkeypatch, tmp_path)
        tab._on_toggle_sample_questions()
        assert tab._sample_questions_opened is True

        tab._on_case_change()
        assert tab._sample_questions_opened is False
        assert tab._showing_sample_questions is False

    def test_reviewed_start_stamps_sticky_focus_even_after_toggling_back(
        self, tk_root, monkeypatch, tmp_path,
    ):
        tab = self._make_tab(tk_root, monkeypatch, tmp_path)
        tab._on_toggle_sample_questions()   # opened once (sticky True)
        tab._on_toggle_sample_questions()   # back to case notes for display
        monkeypatch.setattr(tab, "_on_start", lambda: None)

        tab._on_reviewed_start()
        assert tab.current_case["practice_focus"] == ENGLISH_SPEAKING_FOCUS

    def test_reviewed_start_hides_briefing_and_shows_session_area(
        self, tk_root, monkeypatch, tmp_path,
    ):
        tab = self._make_tab(tk_root, monkeypatch, tmp_path)
        monkeypatch.setattr(tab, "_on_start", lambda: None)
        tab._on_reviewed_start()
        tk_root.update_idletasks()
        assert tab._briefing_scroll.winfo_manager() != "pack"
        assert tab._session_area.winfo_manager() == "pack"

    def test_chart_review_button_opens_sheet_with_current_case(
        self, tk_root, monkeypatch, tmp_path,
    ):
        tab = self._make_tab(tk_root, monkeypatch, tmp_path)
        captured = {}
        monkeypatch.setattr(
            "app.ui.follow_up_tab.show_follow_up_chart_sheet",
            lambda parent, case: captured.update(case=case))
        tab._open_chart_sheet()
        assert captured["case"] is tab.current_case

    def test_case_label_prefers_name_and_title(self):
        from app.ui.follow_up_tab import _case_label

        assert _case_label(SAMPLE_CASE) == "Mr. Arjun Patel · Routine asthma control review"
        assert _case_label({"patient_name": "X", "follow_up_reason": "R"}) == "X · R"
        assert _case_label({"id": "raw_id"}) == "raw_id"
