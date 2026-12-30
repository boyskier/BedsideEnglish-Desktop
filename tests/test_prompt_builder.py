"""Tests for app/analysis/prompt_builder.py — all prompt construction functions."""
import json
import unittest


SAMPLE_CASE = {
    "id": "cardio_001",
    "patient_name": "Mr. Johnson",
    "age": 58,
    "gender": "male",
    "chief_complaint": "chest pain for 2 hours",
    "hpi_details": "substernal, 7/10, radiates to left arm",
    "ideas": "thinks it might be heartburn",
    "concerns": "afraid of heart attack",
    "expectations": "wants reassurance",
    "pmh": "hypertension x5 years",
    "medications": "metformin 1000mg BD",
    "social_hx": "smoker 20 pack-years",
    "reference_soap": {
        "subjective": "58M with chest pain",
        "objective": "ECG required",
        "assessment": "ACS",
        "plan": "Aspirin, ECG",
    },
}

SAMPLE_SCENARIO = {
    "id": "behavioral_001",
    "pd_name": "Dr. Chen",
    "program": "University Hospital Internal Medicine",
    "category": "behavioral",
    "opening_question": "Tell me about yourself.",
}

SAMPLE_EVAL = {
    "name": "History Taking",
    "output_sections": ["scores", "checklist", "ice_empathy", "soap_note", "corrections", "anki_cards", "summary"],
    "metrics": {
        "grammar": {"label": "Grammar", "anchors": {"9-10": "Native-like"}},
        "medical_accuracy": {"label": "Medical Accuracy", "anchors": {}},
        "clinical_reasoning": {"label": "Clinical Reasoning", "anchors": {}},
        "communication_fluency": {"label": "Fluency", "anchors": {}},
    },
    "checklist": [
        {"item": "onset and duration", "required": True},
        {"item": "ICE explored", "required": True},
    ],
    "empathy_markers": ["acknowledged patient concern"],
}

SAMPLE_TRANSCRIPT = [
    {"turn_index": 0, "role": "patient", "text": "Hello, I have chest pain."},
    {"turn_index": 1, "role": "user", "text": "When did it start?"},
    {"turn_index": 2, "role": "patient", "text": "About 2 hours ago."},
]

SAMPLE_CHART_CASE = {
    "id": "chart_test",
    "patient_name": "Mr. Lee",
    "chief_complaint": "chart handoff",
    "persona_override": "You are a senior resident receiving an SBAR handoff.",
    "chart_task": {
        "mode": "team_handoff",
        "student_goal": "Give a concise SBAR from the visible chart.",
        "must_say": ["elevated troponin", "ask for cardiology review"],
    },
    "clinical_chart": {
        "patient": {"name": "Mr. Lee", "age": 62, "location": "ED bay 4"},
        "vitals": [{"label": "BP", "value": "158/94 mmHg", "flag": "high"}],
        "labs": [{"test": "Troponin I", "value": "0.08 ng/mL", "flag": "high"}],
    },
}


class TestBuildPatientPrompt(unittest.TestCase):
    def setUp(self):
        from app.analysis.prompt_builder import build_patient_prompt
        self.prompt = build_patient_prompt(SAMPLE_CASE)

    def test_returns_string(self):
        self.assertIsInstance(self.prompt, str)

    def test_contains_patient_name(self):
        self.assertIn("Mr. Johnson", self.prompt)

    def test_contains_age_and_gender(self):
        self.assertIn("58", self.prompt)
        self.assertIn("male", self.prompt)

    def test_contains_chief_complaint(self):
        self.assertIn("chest pain for 2 hours", self.prompt)

    def test_contains_hpi_details(self):
        self.assertIn("substernal", self.prompt)

    def test_contains_ice(self):
        self.assertIn("heartburn", self.prompt)
        self.assertIn("heart attack", self.prompt)
        self.assertIn("reassurance", self.prompt)

    def test_contains_pmh(self):
        self.assertIn("hypertension", self.prompt)

    def test_contains_medications(self):
        self.assertIn("metformin", self.prompt)

    def test_contains_social_hx(self):
        self.assertIn("smoker", self.prompt)

    def test_contains_session_end_instruction(self):
        self.assertIn('The doctor sets the order, the pace and the ending.',self.prompt)
        self.assertIn('A summary, an explanation or a plan is not the end of the visit',self.prompt)
        self.assertIn('Only when the doctor clearly says goodbye or that the visit is finished',self.prompt)

    def test_hidden_info_instruction_present(self):
        self.assertIn("HIDDEN INFORMATION", self.prompt)

    def test_handles_missing_optional_fields(self):
        """Should not raise on minimal case dict."""
        from app.analysis.prompt_builder import build_patient_prompt
        minimal = {"id": "test", "patient_name": "Mr. X"}
        result = build_patient_prompt(minimal)
        self.assertIsInstance(result, str)
        self.assertIn("Mr. X", result)

    def test_chart_drill_appends_visible_chart_payload(self):
        from app.analysis.prompt_builder import build_patient_prompt
        result = build_patient_prompt(SAMPLE_CHART_CASE)
        self.assertIn("CHART-TO-SPEECH DRILL", result)
        self.assertIn("158/94", result)
        self.assertIn("0.08 ng/mL", result)
        self.assertIn("Do not simply read the", result)


class TestBuildInterviewPrompt(unittest.TestCase):
    def setUp(self):
        from app.analysis.prompt_builder import build_interview_prompt
        self.prompt = build_interview_prompt(SAMPLE_SCENARIO)

    def test_returns_string(self):
        self.assertIsInstance(self.prompt, str)

    def test_contains_pd_name(self):
        self.assertIn("Dr. Chen", self.prompt)

    def test_contains_program(self):
        self.assertIn("University Hospital Internal Medicine", self.prompt)

    def test_contains_category(self):
        self.assertIn("behavioral", self.prompt)

    def test_contains_opening_question(self):
        self.assertIn("Tell me about yourself", self.prompt)

    def test_contains_star_reference(self):
        self.assertIn("STAR", self.prompt)


class TestBuildCustomPrompt(unittest.TestCase):
    def test_embeds_persona(self):
        from app.analysis.prompt_builder import build_custom_prompt
        persona = "You are a hospital administrator reviewing a budget proposal."
        result = build_custom_prompt(persona)
        self.assertIn("hospital administrator", result)

    def test_contains_session_end_instruction(self):
        from app.analysis.prompt_builder import build_custom_prompt
        result = build_custom_prompt("Some persona")
        self.assertIn("end the session", result.lower())

    def test_empty_persona_does_not_raise(self):
        from app.analysis.prompt_builder import build_custom_prompt
        result = build_custom_prompt("")
        self.assertIsInstance(result, str)


class TestBuildAnalysisPrompt(unittest.TestCase):
    def setUp(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        self.prompt = build_analysis_prompt(
            SAMPLE_TRANSCRIPT, SAMPLE_CASE, SAMPLE_EVAL, self_scores=None
        )

    def test_returns_string(self):
        self.assertIsInstance(self.prompt, str)

    def test_contains_case_ground_truth(self):
        self.assertIn("cardio_001", self.prompt)
        self.assertIn("chest pain", self.prompt)

    def test_contains_transcript_turns(self):
        self.assertIn("[Turn 0]", self.prompt)
        self.assertIn("[Turn 1]", self.prompt)
        self.assertIn("[Turn 2]", self.prompt)

    def test_transcript_roles_labelled(self):
        self.assertIn("PATIENT:", self.prompt)
        self.assertIn("USER:", self.prompt)

    def test_contains_rubric_anchors(self):
        self.assertIn("Native-like", self.prompt)

    def test_contains_checklist(self):
        self.assertIn("onset and duration", self.prompt)
        self.assertIn("ICE explored", self.prompt)

    def test_contains_empathy_markers(self):
        self.assertIn("acknowledged patient concern", self.prompt)

    def test_contains_output_schema(self):
        self.assertIn("overall_scores", self.prompt)
        self.assertIn("summary_feedback", self.prompt)

    def test_contains_sections_list(self):
        self.assertIn("scores", self.prompt)
        self.assertIn("soap_note", self.prompt)

    def test_with_self_scores_included(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        self_scores = {"grammar": 5.0, "medical_accuracy": 6.0}
        prompt = build_analysis_prompt(SAMPLE_TRANSCRIPT, SAMPLE_CASE, SAMPLE_EVAL, self_scores)
        self.assertIn("SELF-ASSESSMENT", prompt)

    def test_without_self_scores_no_self_assessment_section(self):
        self.assertNotIn("SELF-ASSESSMENT", self.prompt)

    def test_empty_transcript_does_not_raise(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        result = build_analysis_prompt([], SAMPLE_CASE, SAMPLE_EVAL)
        self.assertIsInstance(result, str)

    def test_custom_criteria_prose_included(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        eval_with_custom = dict(SAMPLE_EVAL)
        eval_with_custom["custom_criteria_prose"] = "Assess if student demonstrates bedside manner."
        prompt = build_analysis_prompt(SAMPLE_TRANSCRIPT, SAMPLE_CASE, eval_with_custom)
        self.assertIn("bedside manner", prompt)

    def test_sections_without_soap_note_omit_soap_instruction(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        eval_no_soap = dict(SAMPLE_EVAL, output_sections=["scores", "summary"])
        prompt = build_analysis_prompt(SAMPLE_TRANSCRIPT, SAMPLE_CASE, eval_no_soap)
        # soap_note key should be in schema template but not required
        self.assertIn("summary_feedback", prompt)

    def test_preclinical_learner_adds_guidance(self):
        from app.analysis.prompt_builder import build_analysis_prompt, PRECLINICAL_GUIDANCE
        eval_data = dict(SAMPLE_EVAL, learner_level="preclinical")
        prompt = build_analysis_prompt(SAMPLE_TRANSCRIPT, SAMPLE_CASE, eval_data)
        self.assertIn(PRECLINICAL_GUIDANCE, prompt)

    def test_student_soap_appends_to_prompt(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        student_soap = {"subjective": "Chest pain."}
        prompt = build_analysis_prompt(SAMPLE_TRANSCRIPT, SAMPLE_CASE, SAMPLE_EVAL, student_soap=student_soap)
        self.assertIn("The student wrote the following SOAP note.", prompt)
        self.assertIn("Chest pain.", prompt)

    def test_fast_pace_context_reward_safe_listening(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        case = dict(SAMPLE_CASE, ai_speaking_pace="challenge")
        prompt = build_analysis_prompt(SAMPLE_TRANSCRIPT, case, SAMPLE_EVAL)
        self.assertIn("safe listening strategies", prompt)
        self.assertIn("reading back key details", prompt)

    def test_chart_drill_analysis_adds_scoring_note(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        prompt = build_analysis_prompt(SAMPLE_TRANSCRIPT, SAMPLE_CHART_CASE, SAMPLE_EVAL)
        self.assertIn("CHART-TO-SPEECH SCORING NOTE", prompt)
        self.assertIn("visible chart data", prompt)
        self.assertIn("Troponin I", prompt)

    def test_help_continue_event_is_disclosed_as_scaffold(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        case = dict(
            SAMPLE_CASE,
            learning_events=[
                {"event_type": "help_continue", "domain": "allergies"},
                {"event_type": "help_continue", "domain": "family_hx"},
            ],
        )
        prompt = build_analysis_prompt(SAMPLE_TRANSCRIPT, case, SAMPLE_EVAL)
        self.assertIn("LIVE LANGUAGE SUPPORT", prompt)
        self.assertIn("2 time(s)", prompt)
        self.assertIn("unaided language retrieval", prompt)

    def test_unknown_section_appends_directly_to_schema_keys(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        eval_data = dict(SAMPLE_EVAL, output_sections=["unknown_custom_section"])
        prompt = build_analysis_prompt(SAMPLE_TRANSCRIPT, SAMPLE_CASE, eval_data)
        self.assertIn("unknown_custom_section", prompt)


class TestPromptConstants(unittest.TestCase):
    def test_all_prompt_constants_are_strings(self):
        from app.analysis import prompt_builder
        self.assertIsInstance(prompt_builder.ANALYSIS_BASE_HEADER, str)
        self.assertIsInstance(prompt_builder.PATIENT_SYSTEM_PROMPT, str)
        self.assertIsInstance(prompt_builder.INTERVIEW_SYSTEM_PROMPT, str)
        self.assertIsInstance(prompt_builder.CUSTOM_SYSTEM_PROMPT, str)

    def test_ai_speaking_pace_instruction_defaults(self):
        from app.analysis.prompt_builder import ai_speaking_pace_instruction
        self.assertIn("US hospital pace", ai_speaking_pace_instruction("fast"))
        self.assertIn("normal US clinic", ai_speaking_pace_instruction("unknown"))

    def test_patient_prompt_has_all_format_fields(self):
        """All {placeholders} in PATIENT_SYSTEM_PROMPT must be fillable."""
        from app.analysis.prompt_builder import PATIENT_SYSTEM_PROMPT
        filled = PATIENT_SYSTEM_PROMPT.format(
            patient_name="X", age=1, gender="F", care_setting="a clinic", chief_complaint="X",
            hpi_details="X", ideas="X", concerns="X", expectations="X",
            pmh="X", medications="X", social_hx="X",
        )
        self.assertIsInstance(filled, str)

    def test_interview_prompt_has_all_format_fields(self):
        from app.analysis.prompt_builder import INTERVIEW_SYSTEM_PROMPT
        filled = INTERVIEW_SYSTEM_PROMPT.format(
            pd_name="Dr. X", program="X Hospital", category="behavioral",
            opening_question="Tell me about yourself."
        )
        self.assertIsInstance(filled, str)


class TestSurvivalAdvancedBetaPrompt(unittest.TestCase):
    """Ledger UI-30: the Survival "Advanced Beta" scene-transition prompts."""

    def _situation(self, **overrides):
        base = {
            "counterpart_role": "a pharmacist",
            "public_brief": "You're at a pharmacy counter.",
            "opener": "Hi there, what can I get for you?",
            "followups": ["side effects", "dosage"],
            "category": "pharmacy",
            "scene_transition_menu": "  - type=\"move\", title=\"Go to the register?\": pay up front",
        }
        base.update(overrides)
        return base

    def test_menu_is_spliced_into_rules_block(self):
        from app.analysis.prompt_builder import build_survival_advanced_beta_prompt
        prompt = build_survival_advanced_beta_prompt(self._situation())
        self.assertIn("propose_scene_transition", prompt)
        self.assertIn('Go to the register?', prompt)
        self.assertNotIn("{scene_transition_menu}", prompt)
        self.assertNotIn("{scene_transition_rules}", prompt)
        self.assertNotIn("{spice}", prompt)

    def test_empty_menu_omits_the_rules_entirely(self):
        from app.analysis.prompt_builder import (
            build_survival_advanced_beta_prompt, build_survival_prompt,
        )
        situation = self._situation(scene_transition_menu="")
        beta = build_survival_advanced_beta_prompt(situation)
        self.assertNotIn("propose_scene_transition", beta)
        # With no menu the beta template collapses to exactly the ordinary
        # Survival prompt (Android's own documented equivalence).
        plain = build_survival_prompt(situation)
        self.assertEqual(beta, plain)

    def test_rapid_fire_falls_back_to_the_plain_builder(self):
        from app.analysis.prompt_builder import build_survival_advanced_beta_prompt
        prompt = build_survival_advanced_beta_prompt({
            "scenario_type": "rapid_fire", "question_samples": ["you okay?"],
        })
        self.assertNotIn("propose_scene_transition", prompt)
        self.assertIn("you okay?", prompt)

    def test_accent_and_style_still_append(self):
        from app.analysis.prompt_builder import build_survival_advanced_beta_prompt
        prompt = build_survival_advanced_beta_prompt(
            self._situation(), accent="uk", style="dense")
        self.assertIn("ACCENT:", prompt)
        self.assertIn("DELIVERY:", prompt)


class TestSceneCharacterPrompt(unittest.TestCase):
    """Ledger UI-30: the stand-in / return-trip prompts for NEW_CHARACTER and RETURN_TO_PREVIOUS."""

    def test_new_character_prompt_names_role_and_previous(self):
        from app.analysis.prompt_builder import build_scene_character_prompt
        prompt = build_scene_character_prompt(
            "front desk staff", "You are at the front desk.", "the pharmacist")
        self.assertIn("front desk staff", prompt)
        self.assertIn("the pharmacist", prompt)
        self.assertIn("propose_scene_transition", prompt)  # return_to_previous rules
        self.assertNotIn("{scene_return_rules}", prompt)
        self.assertNotIn("{new_character_role}", prompt)
        self.assertNotIn("{previous_role}", prompt)

    def test_blank_role_and_scene_get_natural_fallbacks(self):
        from app.analysis.prompt_builder import build_scene_character_prompt
        prompt = build_scene_character_prompt("", "", "")
        self.assertIn("a new person who has just joined the scene", prompt)
        self.assertIn("someone else", prompt)

    def test_scene_return_note_names_who_the_learner_was_with(self):
        from app.analysis.prompt_builder import scene_return_note
        note = scene_return_note("They found the aisle.", "front desk staff")
        self.assertIn("front desk staff", note)
        self.assertIn("They found the aisle.", note)

    def test_scene_return_note_blank_scene_omits_the_recap_sentence(self):
        from app.analysis.prompt_builder import scene_return_note
        note = scene_return_note("", "")
        self.assertIn("someone else", note)
        self.assertNotIn("What happened while they were away", note)


class TestAssignComplexityModifier(unittest.TestCase):
    def _patched_roll(self, value):
        from unittest.mock import patch
        from app.analysis import prompt_builder
        return patch.object(prompt_builder.random, "random", return_value=value)

    def test_does_not_mutate_input(self):
        from app.analysis.prompt_builder import assign_complexity_modifier
        case = dict(SAMPLE_CASE)
        out = assign_complexity_modifier(case)
        self.assertIsNot(out, case)
        self.assertNotIn("active_complexity_modifier", case)

    def test_coaching_mode_never_gets_modifier(self):
        from app.analysis.prompt_builder import assign_complexity_modifier
        case = dict(SAMPLE_CASE, coaching_mode=True)
        with self._patched_roll(0.0):
            out = assign_complexity_modifier(case)
        self.assertNotIn("active_complexity_modifier", out)

    def test_persona_override_never_gets_modifier(self):
        from app.analysis.prompt_builder import assign_complexity_modifier
        case = dict(SAMPLE_CASE, persona_override="You are an attending.")
        with self._patched_roll(0.0):
            out = assign_complexity_modifier(case)
        self.assertNotIn("active_complexity_modifier", out)

    def test_modifier_assigned_when_roll_hits(self):
        from app.analysis import prompt_builder
        with self._patched_roll(0.0):
            out = prompt_builder.assign_complexity_modifier(dict(SAMPLE_CASE))
        self.assertIn(out["active_complexity_modifier"], prompt_builder.COMPLEXITY_MODIFIERS)

    def test_no_modifier_when_roll_misses(self):
        from app.analysis.prompt_builder import assign_complexity_modifier
        with self._patched_roll(0.99):
            out = assign_complexity_modifier(dict(SAMPLE_CASE))
        self.assertNotIn("active_complexity_modifier", out)

    def test_stale_modifier_cleared_before_reroll(self):
        from app.analysis.prompt_builder import assign_complexity_modifier
        case = dict(SAMPLE_CASE, active_complexity_modifier="old twist")
        with self._patched_roll(0.99):
            out = assign_complexity_modifier(case)
        self.assertNotIn("active_complexity_modifier", out)

    def test_patient_prompt_includes_assigned_modifier(self):
        from app.analysis.prompt_builder import build_patient_prompt
        case = dict(SAMPLE_CASE, active_complexity_modifier="SECRET TWIST XYZ")
        self.assertIn("SECRET TWIST XYZ", build_patient_prompt(case))

    def test_patient_prompt_without_modifier_has_no_twist(self):
        from app.analysis.prompt_builder import build_patient_prompt
        self.assertNotIn("COMPLEXITY MODIFIER", build_patient_prompt(dict(SAMPLE_CASE)))

    def test_analysis_prompt_mentions_active_modifier(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        case = dict(SAMPLE_CASE, active_complexity_modifier="SECRET TWIST XYZ")
        prompt = build_analysis_prompt(SAMPLE_TRANSCRIPT, case, SAMPLE_EVAL)
        self.assertIn("behavioral twist", prompt)
        self.assertIn("SECRET TWIST XYZ", prompt)

    def test_analysis_prompt_without_modifier_has_no_twist_note(self):
        from app.analysis.prompt_builder import build_analysis_prompt
        prompt = build_analysis_prompt(SAMPLE_TRANSCRIPT, dict(SAMPLE_CASE), SAMPLE_EVAL)
        self.assertNotIn("behavioral twist", prompt)


if __name__ == "__main__":
    unittest.main()
