"""UI-10 completion gate (docs/parity/specs/UI-10.md): the Team Communication
brief sheet and its tab-level wiring (case picker, pre-session gating, the
in-session reopen hook)."""
import tkinter as tk

import pytest

FULL_CASE = {
    "communication_task": "Consult / referral",
    "urgency": "urgent",
    "team_brief": {
        "case_type": "patient_case",
        "title": "Urgent ICU review: worsening respiratory failure",
        "task": "Consult / referral",
        "urgency": "urgent",
        "patient": "Mr. Thomas Green, 68-year-old man",
        "location": "Ward patient with severe community-acquired pneumonia",
        "situation": "He has respiratory failure and shock.",
        "background": ["Severe community-acquired pneumonia."],
        "current_status": ["SpO2 86% despite 15 L/min.", "BP 88/54, HR 122."],
        "key_data": ["Persistent hypoxemia and hypotension."],
        "treatments": ["Antibiotics and a fluid bolus have been given."],
        "your_request": "State the urgency and ask ICU to come now.",
        "must_include": ["Current oxygen support.", "Vital signs and lactate."],
    },
}

SKILL_DRILL_CASE = {
    "team_brief": {"case_type": "skill_drill", "title": "Read-back drill"},
}

NO_BRIEF_CASE = {"communication_task": "Consult / referral", "id": "broken_case"}


@pytest.fixture()
def tk_root():
    # This file asserts literal English button/label text via t(...); the
    # active UI language is process-global state another test module may have
    # left on a non-English locale (e.g. via reset_for_tests("ko")), so pin it
    # here rather than assuming english is what's active.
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


def _buttons(widget) -> list[tk.Button]:
    found = []
    if isinstance(widget, tk.Button):
        found.append(widget)
    for child in widget.winfo_children():
        found.extend(_buttons(child))
    return found


class TestBriefRendering:
    def test_full_case_renders_header_and_all_sections_in_order(self, tk_root):
        from app.ui.team_communication_brief import show_team_communication_brief

        win = show_team_communication_brief(tk_root, FULL_CASE, on_start=lambda: None)
        tk_root.update_idletasks()
        try:
            labels = _labels(win)
            expected_order = [
                "Urgent ICU review: worsening respiratory failure",  # title
                "Mr. Thomas Green, 68-year-old man",  # patient
                "Situation",
                "Background",
                "Current status",
                "Key data",
                "Already done / pending",
                "Your task",
                "Include in your message",
            ]
            indices = [labels.index(text) for text in expected_order]
            assert indices == sorted(indices), labels
            assert any("Consult / referral" in lbl and "URGENT" in lbl for lbl in labels)
        finally:
            win.destroy()

    def test_header_uses_skill_drill_title_when_case_type_is_skill_drill(self, tk_root):
        from app.ui.team_communication_brief import show_team_communication_brief

        win = show_team_communication_brief(tk_root, SKILL_DRILL_CASE, on_start=lambda: None)
        tk_root.update_idletasks()
        try:
            labels = _labels(win)
            assert "Communication skill drill" in labels
            assert "Team handoff brief" not in labels
        finally:
            win.destroy()

    def test_empty_optional_sections_are_omitted(self, tk_root):
        from app.ui.team_communication_brief import show_team_communication_brief

        case = {
            "team_brief": {
                "title": "Minimal case",
                "situation": "",
                "background": [],
                "your_request": "",
                "must_include": ["Only this one."],
            }
        }
        win = show_team_communication_brief(tk_root, case, on_start=lambda: None)
        tk_root.update_idletasks()
        try:
            labels = _labels(win)
            for absent in ("Situation", "Background", "Current status",
                          "Key data", "Already done / pending", "Your task"):
                assert absent not in labels
            assert "Include in your message" in labels
        finally:
            win.destroy()

    def test_task_and_urgency_fall_back_to_case_root_fields(self, tk_root):
        from app.ui.team_communication_brief import show_team_communication_brief

        case = {
            "communication_task": "Read-back",
            "urgency": "routine",
            "team_brief": {"title": "Fallback case"},
        }
        win = show_team_communication_brief(tk_root, case, on_start=lambda: None)
        tk_root.update_idletasks()
        try:
            labels = _labels(win)
            assert any("Read-back" in lbl and "ROUTINE" in lbl for lbl in labels)
        finally:
            win.destroy()


class TestMissingBrief:
    def test_missing_team_brief_shows_report_message_and_disables_start(self, tk_root):
        from app.ui.team_communication_brief import show_team_communication_brief

        win = show_team_communication_brief(tk_root, NO_BRIEF_CASE, on_start=lambda: None)
        tk_root.update_idletasks()
        try:
            labels = _labels(win)
            assert any("no learner briefing" in lbl for lbl in labels)
            start_buttons = [b for b in _buttons(win) if b.cget("text") == "Start"]
            assert start_buttons and str(start_buttons[0].cget("state")) == "disabled"
        finally:
            win.destroy()

    def test_none_case_is_treated_as_missing_brief(self, tk_root):
        from app.ui.team_communication_brief import show_team_communication_brief

        win = show_team_communication_brief(tk_root, None, on_start=lambda: None)
        tk_root.update_idletasks()
        try:
            assert any("no learner briefing" in lbl for lbl in _labels(win))
        finally:
            win.destroy()


class TestActions:
    def test_start_button_closes_window_and_invokes_callback(self, tk_root):
        from app.ui.team_communication_brief import show_team_communication_brief

        calls = []
        win = show_team_communication_brief(tk_root, FULL_CASE,
                                            on_start=lambda: calls.append(True))
        tk_root.update_idletasks()
        start_btn = next(b for b in _buttons(win) if b.cget("text") == "Start")
        start_btn.invoke()
        tk_root.update_idletasks()
        assert calls == [True]
        assert not win.winfo_exists()

    def test_back_button_closes_window_without_invoking_callback(self, tk_root):
        from app.ui.team_communication_brief import show_team_communication_brief

        calls = []
        win = show_team_communication_brief(tk_root, FULL_CASE,
                                            on_start=lambda: calls.append(True))
        tk_root.update_idletasks()
        back_btn = next(b for b in _buttons(win) if b.cget("text") == "Back")
        back_btn.invoke()
        tk_root.update_idletasks()
        assert calls == []
        assert not win.winfo_exists()

    def test_in_session_reopen_has_no_action_buttons_and_is_not_modal(self, tk_root):
        from app.ui.team_communication_brief import show_team_communication_brief

        win = show_team_communication_brief(tk_root, FULL_CASE, on_start=None,
                                            modal=False)
        tk_root.update_idletasks()
        try:
            assert _buttons(win) == []
            assert tk_root.grab_current() != win
        finally:
            win.destroy()


class TestTabWiring:
    def test_case_label_prefers_brief_title_then_patient_name_then_id(self):
        from app.ui.team_communication_tab import _case_label

        assert _case_label(FULL_CASE) == "Urgent ICU review: worsening respiratory failure"
        assert _case_label({"patient_name": "Fallback patient"}) == "Fallback patient"
        assert _case_label({"id": "raw_id"}) == "raw_id"

    def test_on_start_opens_brief_instead_of_starting_directly(self, tk_root, monkeypatch):
        from app.ui.session_base import SessionBase
        from app.ui.team_communication_tab import TeamCommunicationTab

        tab = TeamCommunicationTab.__new__(TeamCommunicationTab)
        tab.frame = tk.Frame(tk_root)
        tab.current_case = FULL_CASE

        captured = {}

        def fake_show(parent, case, *, on_start=None, modal=True):
            captured["case"] = case
            captured["on_start"] = on_start
            return tk.Toplevel(parent)

        base_start_calls = []
        monkeypatch.setattr(
            "app.ui.team_communication_tab.show_team_communication_brief", fake_show)
        monkeypatch.setattr(SessionBase, "_on_start",
                           lambda self: base_start_calls.append(True))

        tab._on_start()

        assert captured["case"] is FULL_CASE
        assert base_start_calls == []  # not started yet — only the brief opened
        captured["on_start"]()  # simulate pressing Start inside the brief
        assert base_start_calls == [True]

    def test_on_start_without_a_case_falls_back_to_base_no_case_warning(
        self, tk_root, monkeypatch,
    ):
        from app.ui.session_base import SessionBase
        from app.ui.team_communication_tab import TeamCommunicationTab

        tab = TeamCommunicationTab.__new__(TeamCommunicationTab)
        tab.frame = tk.Frame(tk_root)
        tab.current_case = None

        base_start_calls = []
        monkeypatch.setattr(SessionBase, "_on_start",
                           lambda self: base_start_calls.append(True))

        tab._on_start()

        assert base_start_calls == [True]
