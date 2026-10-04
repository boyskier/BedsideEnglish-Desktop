"""LOG-21 — the rubric-context blocks the desktop analysis prompt was missing.

`tests/golden/vectors/eval_prompt_builder.golden.json` pins the schema, the two
rule blocks, and the transcript labelling against Kotlin. It cannot reach the
desktop's own `build_analysis_prompt`, which is the production path and the
place the missing blocks actually had to land.

The gap mattered because the *consumers* were already ported: `correction_evidence`,
`misconception_review` and `session_evaluation_mapper` all read fields no prompt
had ever asked a model to produce.
"""
from __future__ import annotations

import pytest

from app.analysis import eval_prompt_builder
from app.analysis.prompt_builder import build_analysis_prompt

TURNS = [
    {"turn_index": 0, "role": "user", "text": "Hello, what brings you in?"},
    {"turn_index": 1, "role": "patient", "text": "My chest hurts."},
]

EVAL = {
    "output_sections": ["scores", "checklist", "corrections", "summary"],
    "metrics": {"grammar": "anchor"},
}


def prompt(case: dict, eval_data: dict | None = None, **kwargs) -> str:
    return build_analysis_prompt(TURNS, case, eval_data or dict(EVAL), **kwargs)


def clinical(**fields) -> dict:
    return {"id": "cardio_001", "chief_complaint": "Chest pain", **fields}


def everyday(**fields) -> dict:
    return {"id": "surv_001", "mode": "survival", "survival_mode": True, **fields}


# ── the evidence contract reaches the model at all ──────────────────────────
def test_clinical_prompt_carries_both_rule_blocks():
    text = prompt(clinical())
    assert eval_prompt_builder.CORRECTION_EVIDENCE_RULES in text
    assert eval_prompt_builder.MISCONCEPTION_RULES in text


def test_everyday_prompt_drops_the_misconception_rules():
    """An everyday chat has no clinical claims to be wrong about.

    Asking for them anyway invites the model to invent one out of ordinary
    conversation, and the learner is then taught against a belief they never held.
    """
    text = prompt(everyday())
    assert eval_prompt_builder.CORRECTION_EVIDENCE_RULES in text
    assert eval_prompt_builder.MISCONCEPTION_RULES not in text


def test_schema_asks_for_the_fields_the_consumers_read():
    text = prompt(clinical())
    for field in ("pattern_id", "feedback_type", "l1_hypothesis",
                  "error_opportunities", "misconception_review"):
        assert field in text, f"{field} is read by a ported consumer but never requested"


# ── clinical knowledge grounding ────────────────────────────────────────────
def test_curated_clinical_knowledge_is_preferred_ground_truth():
    text = prompt(clinical(clinical_knowledge={"key_facts": ["troponin rises at 3h"]}))
    assert "CURATED CLINICAL KNOWLEDGE" in text
    assert "troponin rises at 3h" in text
    assert "CLINICAL KNOWLEDGE FALLBACK" not in text


def test_a_case_without_curated_knowledge_says_so_explicitly():
    """Silence here is what produces invented doses and guideline citations."""
    text = prompt(clinical())
    assert "CLINICAL KNOWLEDGE FALLBACK" in text
    assert "Never invent a citation, dose, patient fact" in text


def test_everyday_sessions_get_no_clinical_knowledge_block_at_all():
    text = prompt(everyday())
    assert "CLINICAL KNOWLEDGE" not in text


# ── follow-up ───────────────────────────────────────────────────────────────
def test_follow_up_case_gets_its_scoring_note():
    text = prompt(clinical(encounter_type="follow_up"))
    assert "PATIENT FOLLOW-UP SCORING NOTE" in text
    assert "not a first-visit history-taking station" in text


def test_a_first_visit_does_not_get_the_follow_up_note():
    assert "PATIENT FOLLOW-UP SCORING NOTE" not in prompt(clinical())


def test_follow_up_checklist_reuses_the_live_learning_objectives():
    """The learner finishes one checklist; the report must be about that one.

    Follow-up's live checklist is built from learning_objectives, so scoring
    against the eval template's generic list would grade a different exercise.
    """
    text = prompt(
        clinical(encounter_type="follow_up",
                 learning_objectives=["Ask about adherence", "Agree a safety net"]),
        {**EVAL, "checklist": [{"item": "Generic template item"}]},
    )
    assert "Ask about adherence" in text
    assert "Generic template item" not in text


def test_a_first_visit_still_uses_the_template_checklist():
    text = prompt(
        clinical(learning_objectives=["Not a checklist here"]),
        {**EVAL, "checklist": [{"item": "Generic template item"}]},
    )
    assert "Generic template item" in text


def test_case_authored_checklist_beats_the_template():
    text = prompt(
        clinical(evaluation_checklist=[{"item": "Case-specific item"}]),
        {**EVAL, "checklist": [{"item": "Generic template item"}]},
    )
    assert "Case-specific item" in text
    assert "Generic template item" not in text


def test_checklist_carries_the_not_applicable_instruction():
    text = prompt(clinical(evaluation_checklist=[{"item": "x", "applicable": False}]))
    assert "Return every supplied item exactly once" in text
    assert "status=not_applicable" in text


# ── survival advanced beta ──────────────────────────────────────────────────
def test_scene_transition_note_only_appears_for_a_beta_case():
    assert "SCENE TRANSITION NOTE" not in prompt(everyday())
    assert "SCENE TRANSITION NOTE" in prompt(everyday(advanced_beta=True))


def test_scene_note_forbids_scoring_narrator_lines_as_learner_speech():
    text = prompt(everyday(advanced_beta=True))
    assert "[SCENE CHANGE]" in text
    assert "Never score them as learner speech" in text


def test_relay_facts_are_only_included_when_the_errand_happened():
    assert "RELAY TASK SCORING" not in prompt(everyday(advanced_beta=True))
    text = prompt(everyday(advanced_beta=True,
                           relay_facts=[{"fact": "platform 4 at 6:15"}]))
    assert "RELAY TASK SCORING" in text
    assert "platform 4 at 6:15" in text


def test_a_missing_relay_report_must_be_reported_not_graded():
    """The learner may never have been given the chance to give one."""
    text = prompt(everyday(advanced_beta=True, relay_facts=[{"fact": "x"}]))
    assert "never got the opportunity" in text
    assert "do NOT treat it as a failed or inaccurate relay" in text


def test_a_clinical_case_never_gets_the_beta_blocks():
    text = prompt(clinical(advanced_beta=True, relay_facts=[{"fact": "x"}]))
    assert "SCENE TRANSITION NOTE" not in text


# ── practice aids ───────────────────────────────────────────────────────────
def test_an_empty_aids_dict_produces_no_scaffolding_claim():
    """The bug this guard fixes: an aids dict with every flag off used to emit
    "the student used . Do NOT penalize reliance on these aids", describing a
    scaffolded session that never happened."""
    text = prompt(clinical(practice_aids={"open_book": False, "hints_used": 0}))
    assert "PRACTICE AIDS" not in text


def test_a_briefing_is_named_as_removing_the_diagnostic_exercise():
    text = prompt(clinical(practice_aids={"briefed": True}))
    assert "pre-visit briefing naming the diagnosis" in text
    assert "never a diagnostic exercise" in text


def test_the_answer_sheet_is_only_reported_beyond_what_the_briefing_gave():
    """A briefing already hands over sections 1-3; reporting them twice would
    describe the learner as leaning on two aids when they used one."""
    text = prompt(clinical(practice_aids={"briefed": True, "sections_revealed": 3}))
    assert "answer sheet" not in text
    more = prompt(clinical(practice_aids={"briefed": True, "sections_revealed": 4}))
    assert "answer sheet (4 section(s) revealed)" in more


def test_the_answer_sheet_is_reported_without_a_briefing():
    text = prompt(clinical(practice_aids={"sections_revealed": 1}))
    assert "answer sheet (1 section(s) revealed)" in text


def test_the_phrasebook_is_reported_by_level_not_as_a_flag():
    """Reading a frame and reading the finished sentence are different amounts
    of help, and only the second one produced the learner's wording."""
    text = prompt(everyday(practice_aids={"phrasebook_revealed": 3}))
    assert "everyday phrasebook (level 3 of 3)" in text
    assert "read rather than retrieved" in text


def test_closing_script_and_preview_and_follow_up_plan_are_each_named():
    text = prompt(clinical(practice_aids={
        "closing_revealed": 2,
        "phrasebook_previewed": True,
        "follow_up_english_focus": True,
    }))
    assert "closing script (level 2)" in text
    assert "pre-start card" in text
    assert "ready-made follow-up question plan" in text


def test_a_zero_level_aid_is_not_reported():
    text = prompt(clinical(practice_aids={"closing_revealed": 0,
                                          "phrasebook_revealed": 0}))
    assert "PRACTICE AIDS" not in text


# ── learner level and custom criteria ───────────────────────────────────────
def test_a_case_declaring_preclinical_gets_the_guidance():
    """CON-02 moved learner_level onto the case; checking only the eval template
    left every such case scored as if it were a senior learner."""
    assert "PRE-CLINICAL BEGINNER" in prompt(clinical(learner_level="preclinical"))


def test_the_eval_template_can_still_declare_it():
    text = prompt(clinical(), {**EVAL, "learner_level": "preclinical"})
    assert "PRE-CLINICAL BEGINNER" in text


def test_case_custom_criteria_are_used_when_the_template_has_none():
    text = prompt(clinical(custom_criteria_prose="Grade the read-back only."))
    assert "Grade the read-back only." in text


def test_the_template_wins_when_both_declare_criteria():
    text = prompt(clinical(custom_criteria_prose="from case"),
                  {**EVAL, "custom_criteria_prose": "from template"})
    # The case's own copy still appears inside the embedded CASE GROUND TRUTH
    # dump; what matters is which one the criteria *section* names.
    section = text.split("ADDITIONAL EVALUATION CRITERIA:")[1]
    assert section.lstrip().startswith("from template")


@pytest.mark.parametrize("case", [clinical(), everyday()])
def test_the_prompt_is_still_a_single_string(case):
    assert isinstance(prompt(case), str)


# ── LOG-34: every provider builds the prompt through the same builder ───────
@pytest.mark.parametrize("module_name", [
    "app.api.gemini_service", "app.api.claude_service", "app.api.openai_service",
])
def test_every_service_exposes_both_evaluate_entry_points(module_name):
    import importlib
    module = importlib.import_module(module_name)
    assert callable(getattr(module, "evaluate_session"))
    assert callable(getattr(module, "evaluate_session_with_usage"))


@pytest.mark.parametrize("module_name,delegate", [
    ("app.api.gemini_service", "generate_content"),
    ("app.api.claude_service", "generate_content"),
    ("app.api.openai_service", "generate_content"),
])
def test_evaluate_session_hands_the_builder_output_straight_down(
        monkeypatch, module_name, delegate):
    """The wrapper's only job is that no service invents its own prompt.

    A backend that assembled one would score the same session against a
    different contract depending on which key the learner happened to have.
    """
    import importlib
    module = importlib.import_module(module_name)
    seen = {}
    monkeypatch.setattr(module, delegate,
                        lambda key, model, prompt, system: seen.update(
                            prompt=prompt, system=system) or "{}")
    module.evaluate_session("k", "m", '[{"role":"user","text":"Hi"}]', "{}", "ko")
    expected_system, expected_prompt = eval_prompt_builder.build_eval_prompts(
        '[{"role":"user","text":"Hi"}]', "{}", "ko")
    assert seen["system"] == expected_system
    assert seen["prompt"] == expected_prompt


def test_evaluate_session_passes_the_domain_through(monkeypatch):
    from app.api import claude_service
    seen = {}
    monkeypatch.setattr(claude_service, "generate_content",
                        lambda key, model, prompt, system: seen.update(system=system) or "{}")
    claude_service.evaluate_session("k", "m", "[]", "{}", "ko",
                                    analysis_domain=eval_prompt_builder.DOMAIN_EVERYDAY)
    assert "second-language conversation coach" in seen["system"]
    assert "naturalness_score" in seen["system"]
