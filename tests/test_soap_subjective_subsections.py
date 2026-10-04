"""The six history-taking subsections of the AI SOAP note.

Migrated from Android's 2026-09-01 change (`SoapSubjectiveSubsectionTest.kt`,
`EvalPromptSubjectiveContractTest.kt`, `DocxSoapSubjectiveExportTest.kt`).

The feature exists to keep one distinction visible: an area the learner never
asked about is *not* the same as an area the patient denied. Without it the
evaluator fills the note from the case file — the answer key it is given for
scoring — and the learner reads back a history they never actually took.
"""
import json
import os
import tkinter as tk

import pytest

from app.analysis import eval_prompt_builder, prompt_builder
from app.analysis.soap_note_formatter import (
    SOAP_NOT_ELICITED, SOAP_SUBJECTIVE_SUBSECTIONS, flatten_soap_note,
    format_soap_for_display, format_soap_subjective, not_elicited_ranges,
    presentation_soap_sections, soap_note_to_text,
)


class TestFormatSoapSubjective:
    def test_all_six_subsections_render_in_teaching_order(self):
        note = {
            "cc": "chest pain", "hpi": "2 hours, radiates to left arm",
            "pmhx": "HTN on lisinopril", "fhx": "father MI at 62",
            "shx": "denies smoking", "ros": "denies dyspnoea",
        }
        assert format_soap_subjective(note) == (
            "CC: chest pain\n"
            "PI/HPI: 2 hours, radiates to left arm\n"
            "PMHx: HTN on lisinopril\n"
            "FHx: father MI at 62\n"
            "SHx: denies smoking\n"
            "ROS: denies dyspnoea"
        )

    def test_an_unasked_area_becomes_the_marker_but_a_denial_is_kept(self):
        """The whole point: "denies smoking" is elicited, silence is not."""
        rendered = format_soap_subjective(
            {"cc": "chest pain", "hpi": "2 hours", "shx": "denies smoking"}
        )
        assert "SHx: denies smoking" in rendered
        assert f"PMHx: {SOAP_NOT_ELICITED}" in rendered
        assert f"FHx: {SOAP_NOT_ELICITED}" in rendered
        assert f"ROS: {SOAP_NOT_ELICITED}" in rendered

    @pytest.mark.parametrize("value", ["", "   ", None])
    def test_blank_and_null_count_as_never_asked(self, value):
        rendered = format_soap_subjective({"cc": "cough", "pmhx": value})
        assert f"PMHx: {SOAP_NOT_ELICITED}" in rendered

    def test_provider_alias_keys_are_accepted(self):
        note = {
            "chief_complaint": "headache",
            "history_of_present_illness": "3 days",
            "past_medical_history": "migraine",
            "family_history": "none",
            "social_history": "non-smoker",
            "review_of_systems": "no visual change",
        }
        assert SOAP_NOT_ELICITED not in format_soap_subjective(note)

    def test_unknown_key_is_appended_rather_than_dropped(self):
        rendered = format_soap_subjective({"cc": "cough", "ice": "worried about TB"})
        assert rendered.endswith("ICE: worried about TB")

    def test_empty_object_is_six_unasked_areas(self):
        rendered = format_soap_subjective({})
        assert rendered.split("\n") == [
            f"{section.label}: {SOAP_NOT_ELICITED}"
            for section in SOAP_SUBJECTIVE_SUBSECTIONS
        ]

    def test_a_legacy_plain_string_passes_through_untouched(self):
        """Sessions stored before this change must keep rendering as before."""
        assert format_soap_subjective("58M with 2hr chest pain") == \
            "58M with 2hr chest pain"

    def test_missing_section_is_empty_not_a_marker(self):
        assert format_soap_subjective(None) == ""


class TestFlattenSoapNote:
    def test_structured_subjective_opens_its_own_block(self):
        flattened = flatten_soap_note({
            "subjective": {"cc": "chest pain", "shx": "denies smoking"},
            "objective": "BP 120/80", "assessment": "possible ACS", "plan": "ECG",
        })
        assert flattened.startswith("SUBJECTIVE:\nCC: chest pain\n")
        assert "\nOBJECTIVE: BP 120/80\nASSESSMENT: possible ACS\nPLAN: ECG" in flattened

    def test_legacy_flat_note_keeps_the_old_one_line_form(self):
        assert flatten_soap_note({
            "subjective": "chest pain", "objective": "BP 120/80",
            "assessment": "GERD", "plan": "PPI",
        }) == "SUBJECTIVE: chest pain\nOBJECTIVE: BP 120/80\nASSESSMENT: GERD\nPLAN: PPI"

    def test_unknown_sections_are_appended_after_soap(self):
        assert flatten_soap_note(
            {"plan": "PPI", "subjective": "chest pain", "triage": "ESI 2"}
        ) == "SUBJECTIVE: chest pain\nPLAN: PPI\nTRIAGE: ESI 2"

    def test_a_json_string_from_the_sessions_table_is_flattened(self):
        stored = json.dumps({
            "subjective": {"cc": "chest pain"}, "objective": "BP 120/80",
        })
        assert soap_note_to_text(stored).startswith("SUBJECTIVE:\nCC: chest pain\n")

    def test_non_json_text_survives_soap_note_to_text(self):
        assert soap_note_to_text("S: chest pain") == "S: chest pain"


class TestSubsectionsSurviveTheDisplaySplit:
    def test_subsection_labels_stay_inside_the_s_section(self):
        """CC:/PI/HPI: are section *body*, not S/O/A/P headers."""
        note = flatten_soap_note({
            "subjective": {"cc": "chest pain", "shx": "denies smoking"},
            "objective": "BP 120/80", "assessment": "ACS", "plan": "ECG",
        })
        displayed = format_soap_for_display(note)
        s_block = displayed.split("\n\nO:")[0]
        assert "CC: chest pain" in s_block
        assert f"FHx: {SOAP_NOT_ELICITED}" in s_block
        assert displayed.count("O:\nBP 120/80") == 1

    def test_presentation_sheet_shows_subsections_not_a_dict_repr(self):
        sections = presentation_soap_sections({
            "subjective": {"cc": "chest pain"}, "plan": "ECG",
        })
        assert sections[0][0] == "S  Subjective"
        assert sections[0][1].startswith("CC: chest pain\n")
        assert "{" not in sections[0][1]


class TestNotElicitedRanges:
    def test_every_marker_is_located_case_insensitively(self):
        text = "CC: cough\nPMHx: Not elicited\nFHx: not  elicited"
        spans = not_elicited_ranges(text)
        assert [text[a:b] for a, b in spans] == ["Not elicited", "not  elicited"]

    def test_a_denial_is_never_marked(self):
        assert not_elicited_ranges("SHx: denies smoking") == []

    def test_offsets_index_the_original_string(self):
        text = format_soap_subjective({"cc": "cough"})
        for start, end in not_elicited_ranges(text):
            assert text[start:end].lower().startswith("not")


class TestPromptContract:
    """The prompt and the formatter have to agree on one literal marker."""

    def test_the_marker_string_is_the_one_the_prompt_asks_for(self):
        assert SOAP_NOT_ELICITED in eval_prompt_builder.CLINICAL_SUBJECTIVE_RULES
        assert SOAP_NOT_ELICITED in eval_prompt_builder.CLINICAL_SCHEMA

    def test_the_schema_names_exactly_the_six_preferred_keys_in_order(self):
        """The schema is prose-annotated, not parseable JSON — match on order."""
        schema = eval_prompt_builder.CLINICAL_SCHEMA
        start = schema.index('"soap_note"')
        end = schema.index('"objective"', start)
        block = schema[start:end]
        preferred = [section.keys[0] for section in SOAP_SUBJECTIVE_SUBSECTIONS]
        assert [line.split('"')[1] for line in block.split("\n")
                if line.startswith("      ")] == preferred

    def test_clinical_eval_prompt_carries_the_subjective_rules(self):
        system, _ = eval_prompt_builder.build_eval_prompts(
            "[turn 0] learner: hello", "{}", "ko", domain="clinical")
        assert "SUBJECTIVE / HISTORY-TAKING RULES" in system

    def test_everyday_eval_prompt_does_not(self):
        """An everyday chat has no history to take — asking invites invention."""
        system, _ = eval_prompt_builder.build_eval_prompts(
            "[turn 0] learner: hello", "{}", "ko", domain="everyday")
        assert "SUBJECTIVE / HISTORY-TAKING RULES" not in system

    def test_prompt_version_records_the_new_contract(self):
        assert eval_prompt_builder.PROMPT_VERSION == \
            "gec-evidence-v6-subjective-subsections"

    def test_production_analysis_prompt_carries_the_rules_for_clinical_only(self):
        turns = [{"turn_index": 0, "role": "doctor", "text": "What brings you in?"}]
        clinical = prompt_builder.build_analysis_prompt(
            turns, {"id": "cardio_001", "name": "Chest pain"}, {})
        assert "SUBJECTIVE / HISTORY-TAKING RULES" in clinical
        assert '"cc": "chief complaint' in clinical

        everyday = prompt_builder.build_analysis_prompt(
            turns, {"id": "lounge_001", "analysis_domain": "everyday"}, {})
        assert "SUBJECTIVE / HISTORY-TAKING RULES" not in everyday


class TestDocxExport:
    def test_subjective_exports_as_subsections_with_red_markers(self, tmp_path):
        from app.export.docx_exporter import generate_report
        from docx import Document
        from docx.shared import RGBColor

        session = {
            "created_at": "2026-09-01T09:00:00", "mode": "encounter",
            "case_name": "Cardio 001", "duration_seconds": 300,
            "raw_claude_response": json.dumps({"soap_note": {
                "subjective": {"cc": "chest pain", "shx": "denies smoking"},
                "objective": "BP 120/80", "assessment": "possible ACS",
                "plan": "ECG",
            }}),
        }
        out = str(tmp_path / "report.docx")
        generate_report(session, out)

        doc = Document(out)
        body = "\n".join(p.text for p in doc.paragraphs)
        assert "CC: chest pain" in body
        assert f"PMHx: {SOAP_NOT_ELICITED}" in body
        assert "SHx: denies smoking" in body

        red = RGBColor(0xCC, 0x00, 0x00)
        marked = [run.text for p in doc.paragraphs for run in p.runs
                  if run.font.color is not None and run.font.color.rgb == red]
        assert marked and set(marked) == {SOAP_NOT_ELICITED}


@pytest.mark.skipif(not os.environ.get("DISPLAY") and os.name != "nt",
                    reason="tkinter needs a display")
class TestFeedbackWindowSoapTab:
    def test_marker_is_tagged_red_and_the_legend_is_shown(self):
        from app.ui.feedback_window import FeedbackWindow

        try:
            root = tk.Tk()
        except tk.TclError:
            pytest.skip("no tk display")
        root.withdraw()
        try:
            window = FeedbackWindow.__new__(FeedbackWindow)
            window._is_demo = False
            window.session = {"student_soap_note": "", "reference_soap": ""}
            window.analysis = {"soap_note": {
                "subjective": {"cc": "chest pain", "shx": "denies smoking"},
                "objective": "BP 120/80", "assessment": "ACS", "plan": "ECG",
            }}
            window._build_student_soap_editor = lambda parent: None
            frame = tk.Frame(root)
            window._build_soap_tab(frame)

            texts = _descendants(frame, tk.Text)
            subjective = next(
                widget for widget in texts
                if "CC: chest pain" in widget.get("1.0", tk.END)
            )
            assert f"PMHx: {SOAP_NOT_ELICITED}" in subjective.get("1.0", tk.END)
            assert subjective.tag_ranges("not_elicited")
            assert str(subjective.tag_cget("not_elicited", "foreground")) == "#dc2626"

            labels = [w.cget("text") for w in _descendants(frame, tk.Label)]
            assert any("Not elicited" in str(text) and "denial" in str(text)
                       for text in labels)
        finally:
            root.destroy()


def _descendants(widget, cls):
    found = []
    for child in widget.winfo_children():
        if isinstance(child, cls):
            found.append(child)
        found.extend(_descendants(child, cls))
    return found
