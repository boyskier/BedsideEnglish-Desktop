"""UI-11 completion gate (docs/parity/specs/UI-11.md): the presentation SOAP
parsing rules, the reference sheet widget, the control-row entry-button
gating, and the SOAP-note carry-forward into the presentation case."""
import tkinter as tk

import pytest

from app.analysis.soap_note_formatter import presentation_soap_sections
from app.analysis.presentation_builder import (
    AI_SOAP_FIELD, STUDENT_SOAP_FIELD, build_presentation_case,
)
from app.ui.presentation_soap_sheet import (
    has_presentation_soap, show_presentation_soap_sheet,
)


class TestPresentationSoapSections:
    def test_structured_json_string_splits_into_four_labelled_sections(self):
        note = '{"subjective": "Chest pain", "objective": "BP 140/90", ' \
               '"assessment": "ACS", "plan": "Admit, serial troponins"}'
        sections = presentation_soap_sections(note)
        assert sections == [
            ("S  Subjective", "Chest pain"),
            ("O  Objective", "BP 140/90"),
            ("A  Assessment", "ACS"),
            ("P  Plan", "Admit, serial troponins"),
        ]

    def test_json_dict_object_input_works_without_string_encoding(self):
        note = {"subjective": "S text", "plan": "P text"}
        sections = presentation_soap_sections(note)
        assert sections == [("S  Subjective", "S text"), ("P  Plan", "P text")]

    def test_marker_text_splits_via_soap_sections(self):
        note = "S: Chest pain\nO: BP 140/90\nA: ACS\nP: Admit"
        sections = presentation_soap_sections(note)
        assert sections == [
            ("S  Subjective", "Chest pain"),
            ("O  Objective", "BP 140/90"),
            ("A  Assessment", "ACS"),
            ("P  Plan", "Admit"),
        ]

    def test_unrecognized_text_becomes_one_unlabelled_section(self):
        note = "Patient improving overall, plan to discharge tomorrow."
        assert presentation_soap_sections(note) == [(None, note)]

    def test_empty_and_missing_input_returns_empty_list(self):
        assert presentation_soap_sections("") == []
        assert presentation_soap_sections(None) == []
        assert presentation_soap_sections("   ") == []

    def test_json_with_empty_fields_omits_them(self):
        note = '{"subjective": "", "objective": "BP normal", "assessment": "", "plan": ""}'
        assert presentation_soap_sections(note) == [("O  Objective", "BP normal")]


class TestHasPresentationSoap:
    def test_true_when_either_field_present(self):
        assert has_presentation_soap({AI_SOAP_FIELD: "S: ok"})
        assert has_presentation_soap({STUDENT_SOAP_FIELD: "S: ok"})

    def test_false_when_neither_field_present_or_blank(self):
        assert not has_presentation_soap({})
        assert not has_presentation_soap({AI_SOAP_FIELD: "   "})
        assert not has_presentation_soap(None)


class TestBuildPresentationCaseCarriesSoapForward:
    BASE_SESSION = {
        "id": 42,
        "mode": "encounter",
        "case_name": "Chest pain",
        "raw_case_json": '{"id": "cardio_001", "patient_name": "Test Patient", '
                         '"chief_complaint": "chest pain"}',
        "raw_transcript": '[{"role": "user", "text": "Hello"}]',
    }

    def test_soap_note_and_student_soap_note_are_carried_forward(self):
        session = dict(self.BASE_SESSION, soap_note="S: fine\nP: discharge",
                       student_soap_note='{"subjective": "my note"}')
        case = build_presentation_case(session)
        assert case[AI_SOAP_FIELD] == "S: fine\nP: discharge"
        assert case[STUDENT_SOAP_FIELD] == '{"subjective": "my note"}'

    def test_missing_soap_fields_are_simply_absent_not_empty_strings(self):
        case = build_presentation_case(dict(self.BASE_SESSION))
        assert AI_SOAP_FIELD not in case
        assert STUDENT_SOAP_FIELD not in case

    def test_reference_soap_is_never_copied_into_the_presentation_case(self):
        # This aid is a memory support for what the student produced, not an
        # answer key — the case ground truth's reference_soap must not leak in.
        session = dict(self.BASE_SESSION)
        session["raw_case_json"] = (
            '{"id": "cardio_001", "patient_name": "Test Patient", '
            '"chief_complaint": "chest pain", '
            '"reference_soap": {"plan": "answer key plan"}}'
        )
        case = build_presentation_case(session)
        assert "reference_soap" not in case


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


class TestSheetRendering:
    def test_single_source_renders_without_tab_chips(self, tk_root):
        from tkinter import ttk

        case = {AI_SOAP_FIELD: "S: Chest pain\nP: Admit"}
        win = show_presentation_soap_sheet(tk_root, case)
        tk_root.update_idletasks()
        try:
            def radiobuttons(w):
                found = [c for c in w.winfo_children() if isinstance(c, ttk.Radiobutton)]
                for c in w.winfo_children():
                    found.extend(radiobuttons(c))
                return found
            assert radiobuttons(win) == []
            labels = _labels(win)
            assert "S  Subjective" in labels
            assert "Chest pain" in labels
        finally:
            win.destroy()

    def test_two_sources_render_chips_and_default_to_ai_first(self, tk_root):
        from tkinter import ttk

        case = {AI_SOAP_FIELD: "S: AI note", STUDENT_SOAP_FIELD: "S: My note"}
        win = show_presentation_soap_sheet(tk_root, case)
        tk_root.update_idletasks()
        try:
            def radiobuttons(w):
                found = [c for c in w.winfo_children() if isinstance(c, ttk.Radiobutton)]
                for c in w.winfo_children():
                    found.extend(radiobuttons(c))
                return found
            chips = radiobuttons(win)
            assert {c.cget("text") for c in chips} == {"AI SOAP", "My SOAP"}
            assert "AI note" in _labels(win)
            assert "My note" not in _labels(win)

            student_chip = next(c for c in chips if c.cget("text") == "My SOAP")
            student_chip.invoke()
            tk_root.update_idletasks()
            assert "My note" in _labels(win)
            assert "AI note" not in _labels(win)
        finally:
            win.destroy()

    def test_unlabelled_note_renders_as_single_card_without_a_section_title(self, tk_root):
        text = "Just some free-form notes with no SOAP structure at all."
        win = show_presentation_soap_sheet(tk_root, {AI_SOAP_FIELD: text})
        tk_root.update_idletasks()
        try:
            assert text in _labels(win)
        finally:
            win.destroy()

    def test_no_sources_returns_none_and_creates_no_window(self, tk_root):
        assert show_presentation_soap_sheet(tk_root, {}) is None

    def test_sheet_is_never_modal(self, tk_root):
        case = {AI_SOAP_FIELD: "S: note"}
        win = show_presentation_soap_sheet(tk_root, case)
        tk_root.update_idletasks()
        try:
            assert tk_root.grab_current() != win
        finally:
            win.destroy()


class TestEncounterTabButtonGating:
    def _bare_tab(self, tk_root):
        from app.ui.encounter_tab import EncounterTab
        from tkinter import ttk

        tab = EncounterTab.__new__(EncounterTab)
        tab.frame = tk.Frame(tk_root)
        tab._presentation_soap_btn = ttk.Button(tab.frame, text="SOAP")
        return tab

    def test_button_shown_for_presentation_case_with_soap_note(self, tk_root):
        tab = self._bare_tab(tk_root)
        tab.current_case = {"system": "presentation", AI_SOAP_FIELD: "S: note"}
        tab._refresh_presentation_soap_button()
        assert tab._presentation_soap_btn.winfo_manager() == "pack"

    def test_button_hidden_for_presentation_case_without_soap_note(self, tk_root):
        tab = self._bare_tab(tk_root)
        tab.current_case = {"system": "presentation"}
        tab._refresh_presentation_soap_button()
        assert tab._presentation_soap_btn.winfo_manager() != "pack"

    def test_button_hidden_for_non_presentation_case_even_with_soap_field(self, tk_root):
        tab = self._bare_tab(tk_root)
        tab.current_case = {"system": "cardio", AI_SOAP_FIELD: "S: note"}
        tab._refresh_presentation_soap_button()
        assert tab._presentation_soap_btn.winfo_manager() != "pack"

    def test_button_hides_again_after_switching_away_from_presentation(self, tk_root):
        tab = self._bare_tab(tk_root)
        tab.current_case = {"system": "presentation", AI_SOAP_FIELD: "S: note"}
        tab._refresh_presentation_soap_button()
        assert tab._presentation_soap_btn.winfo_manager() == "pack"

        tab.current_case = {"system": "cardio"}
        tab._refresh_presentation_soap_button()
        assert tab._presentation_soap_btn.winfo_manager() != "pack"
