"""Nursing track contract — port of Android's ``NursingTrackTest.kt``.

The track's design promise is that extending it is content-only: drop a JSON
into ``data/cases/nursing/`` and it appears, routes, and scores without a code
change. These tests hold the contract that makes that true, over every case in
the folder rather than a fixed list — so a case added later is covered the
moment it lands.

Not ported: ``theBuildValidatorKnowsEveryFamilyPathwayAndCounterpart`` (it reads
Android's ``build.gradle.kts``; the desktop has no build-time validator — the
content checks below are that validator here).
"""
from __future__ import annotations

import json
import os

import pytest

import config
from app.analysis import nursing_scorecard, nursing_track
from app.analysis.prompt_builder import build_analysis_prompt, build_patient_prompt

CASES_DIR = os.path.join(config.CASES_DIR, "nursing")


def _nursing_cases() -> list[tuple[str, dict]]:
    names = sorted(name for name in os.listdir(CASES_DIR) if name.endswith(".json"))
    assert names, "data/cases/nursing must contain cases"
    cases = []
    for name in names:
        with open(os.path.join(CASES_DIR, name), encoding="utf-8") as handle:
            cases.append((name, json.load(handle)))
    return cases


NURSING_CASES = _nursing_cases()
CASE_IDS = [name for name, _ in NURSING_CASES]


def _catalog() -> list[dict]:
    return [nursing_track.catalog_row(case, f"cases/nursing/{name}") for name, case in NURSING_CASES]


def _prompt(case: dict, eval_data: dict | None = None) -> str:
    return build_analysis_prompt([], case, eval_data or {})


# ── Content contract ────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,case", NURSING_CASES, ids=CASE_IDS)
def test_every_case_declares_the_nursing_session_mode(name, case):
    assert nursing_track.is_nursing_case(case), f"{name} must declare session_mode nursing"


@pytest.mark.parametrize("name,case", NURSING_CASES, ids=CASE_IDS)
def test_every_case_declares_a_task_family_the_picker_can_render(name, case):
    task = case.get("nursing_task")
    assert task in nursing_track.TASK_FAMILIES, f"{name} declares nursing_task {task!r}"
    # The picker's filter chips read `nursing_task`; the in-session brief header
    # reads `team_brief.task`. If they drift, a case is filed under one family
    # and briefed as another.
    assert case["team_brief"].get("task") == task, f"{name} team_brief.task must match nursing_task"


@pytest.mark.parametrize("name,case", NURSING_CASES, ids=CASE_IDS)
def test_every_case_declares_an_eval_template_that_ships(name, case):
    template = case.get("eval_template")
    assert os.path.isfile(os.path.join(config.EVAL_DIR, f"{template}.json")), (
        f"{name} declares eval_template {template!r}, which has no data/eval/{template}.json"
    )
    # ...and the loader the picker will use resolves to that rubric, not a default.
    assert nursing_track.load_eval_template(case).get("metrics"), name


@pytest.mark.parametrize("name,case", NURSING_CASES, ids=CASE_IDS)
def test_every_case_carries_a_complete_learner_visible_brief(name, case):
    for key in ("id", "patient_name", "chief_complaint", "kickoff_text", "persona_override"):
        assert str(case.get(key) or "").strip(), f"{name} is missing {key}"
    brief = case.get("team_brief")
    assert isinstance(brief, dict), f"{name} must provide a learner-visible team_brief"
    for key in ("case_type", "title", "task", "situation", "your_request"):
        assert str(brief.get(key) or "").strip(), f"{name} team_brief is missing {key}"
    assert nursing_track.must_include(case), f"{name} team_brief.must_include must not be empty"


def test_case_ids_are_unique():
    ids = [case.get("id") for _, case in NURSING_CASES]
    assert len(ids) == len(set(ids)), "nursing case ids must be unique"


def test_every_nursing_rubric_is_scoreable():
    templates = {case.get("eval_template") for _, case in NURSING_CASES}
    assert templates, "expected at least one nursing rubric in use"
    for template in templates:
        with open(os.path.join(config.EVAL_DIR, f"{template}.json"), encoding="utf-8") as handle:
            rubric = json.load(handle)
        metrics = rubric.get("metrics")
        assert isinstance(metrics, dict) and metrics, f"{template} has no metrics"
        for metric, body in metrics.items():
            assert body.get("anchors"), f"{template}.{metric} has no anchors"
        checklist = rubric.get("checklist")
        assert isinstance(checklist, list) and checklist, f"{template} has no checklist"
        for index, entry in enumerate(checklist):
            assert str(entry.get("item") or "").strip(), f"{template} checklist[{index}] has no item text"
        assert any(entry.get("required") is True for entry in checklist), (
            f"{template} must mark at least one checklist item required"
        )


def test_every_task_family_has_at_least_one_case():
    # A family with no cases would render a curriculum the picker cannot deliver.
    present = {case.get("nursing_task") for _, case in NURSING_CASES}
    for family in nursing_track.TASK_FAMILIES:
        assert family in present, f"task family {family!r} has no cases"


@pytest.mark.parametrize("name,case", NURSING_CASES, ids=CASE_IDS)
def test_every_case_names_its_goals_and_counterpart(name, case):
    pathways = case.get("nursing_pathways")
    assert isinstance(pathways, list) and pathways, f"{name} must list nursing_pathways"
    for pathway in pathways:
        assert pathway in nursing_track.PATHWAYS, f"{name} has unknown pathway {pathway}"
    assert case.get("counterpart") in nursing_track.COUNTERPARTS, name


def test_oet_role_plays_follow_the_exam_format():
    oet = [(n, c) for n, c in NURSING_CASES if c.get("nursing_task") == nursing_track.FAMILY_OET]
    assert oet, "expected shipped OET role-plays"
    for name, case in oet:
        assert case.get("eval_template") == "nursing_oet_roleplay", name
        assert case.get("counterpart") in ("patient", "relative"), name
        assert case.get("station_minutes") == 5, f"{name} must be a 5-minute role-play"
        assert "oet" in nursing_track.parse_pathways(case.get("nursing_pathways")), name
        assert 3 <= len(nursing_track.must_include(case)) <= 6, f"{name}: an OET card has 3-6 task bullets"
        assert nursing_track.framework_of(case) == nursing_track.FRAMEWORK_OET
        assert nursing_track.station_seconds(case) == 300


def test_job_interviews_are_with_an_interviewer():
    for name, case in NURSING_CASES:
        if case.get("nursing_task") == nursing_track.FAMILY_INTERVIEW:
            assert case.get("counterpart") == "interviewer", name
            assert case.get("eval_template") == "nursing_job_interview", name


def test_every_goal_has_scenarios_in_every_core_family():
    # What a learner sees after choosing a goal chip: the OET goal needs OET
    # cards, and the US goal needs the ward skills a new US RN is judged on.
    cards = nursing_track.cards(_catalog())
    oet_cards = nursing_track.filter_by_pathway(cards, nursing_track.PATHWAY_OET)
    assert any(card.task_family == nursing_track.FAMILY_OET for card in oet_cards)
    us = {card.task_family for card in nursing_track.filter_by_pathway(cards, nursing_track.PATHWAY_US)}
    for family in (nursing_track.FAMILY_HANDOVER, nursing_track.FAMILY_EDUCATION,
                   nursing_track.FAMILY_BEDSIDE, nursing_track.FAMILY_SPEAK_UP,
                   nursing_track.FAMILY_INTERVIEW):
        assert family in us, f"US goal has no {family!r} scenario"


# ── Picker behaviour ────────────────────────────────────────────────────────

def test_every_case_survives_the_catalog_round_trip_into_a_card():
    cards = nursing_track.cards(_catalog())
    assert len(cards) == len(NURSING_CASES), "every nursing case must produce a card"
    for card in cards:
        assert card.title.strip(), f"card {card.id} has no title"
        assert card.description.strip(), f"card {card.id} has no description"
        assert card.task_family.strip(), f"card {card.id} has no task family"
        # The picker never opens a full case JSON to draw the list; it must be
        # able to load the real file when the learner taps through.
        loaded = nursing_track.load_case(card)
        assert loaded is not None and loaded.get("id") == card.id, card.asset_path


def test_load_cards_reads_the_shipped_folder():
    cards = nursing_track.load_cards()
    assert [card.id for card in cards] == [card.id for card in nursing_track.cards(_catalog())]
    assert nursing_track.load_cards(os.path.join(config.DATA_DIR, "no_such_dir")) == []


def test_cards_carry_pathways_counterpart_and_station_length_from_the_catalog():
    row = {
        "group": nursing_track.CATALOG_GROUP,
        "asset_path": "cases/nursing/oet_x.json",
        "nursing_pathways": "us, OET,bogus",
        "counterpart": "Relative",
        "station_minutes": "5",
    }
    card = nursing_track.card_from(row)
    assert card.pathways == ("oet", "us"), "order normalised, unknown ids dropped"
    assert card.counterpart == "relative"
    assert card.station_minutes == 5
    assert nursing_track.ordered_pathways([card]) == ["oet", "us"]
    assert nursing_track.filter_by_pathway([card], "oet") == [card]
    assert nursing_track.filter_by_pathway([card], "uk_au") == []


def test_cards_are_grouped_in_curriculum_order():
    ranks = [nursing_track.task_family_rank(card.task_family) for card in nursing_track.cards(_catalog())]
    assert ranks == sorted(ranks), "cards must be sorted by task family rank"


def test_cards_ignore_rows_from_other_groups():
    foreign = {"asset_path": "cases/cardio/chest_pain.json", "group": "cardio", "id": "cardio_1"}
    assert nursing_track.cards([foreign]) == [], "a non-nursing row must never become a nursing card"


def test_card_from_rejects_a_row_with_no_asset_to_open():
    row = {"group": nursing_track.CATALOG_GROUP, "id": "orphan"}
    assert nursing_track.card_from(row) is None


def test_chips_show_only_families_that_have_cases_and_keep_curriculum_order():
    chips = nursing_track.ordered_task_families(
        ["Bedside care", "Handover & escalation", "Bedside care", ""]
    )
    assert chips == ["Handover & escalation", "Bedside care"]


def test_an_unknown_task_family_is_demoted_rather_than_dropped():
    # A typo'd family that somehow shipped must stay reachable, just last —
    # losing the case entirely would be the worse failure.
    chips = nursing_track.ordered_task_families(["Zzz unknown", "Patient education"])
    assert chips == ["Patient education", "Zzz unknown"]
    assert nursing_track.task_family_rank("Zzz unknown") == 2 ** 31 - 1


# ── Desktop picker helpers (Android keeps these inside PracticeScreen.kt) ────

def test_card_meta_line_reads_minutes_then_counterpart():
    card = nursing_track.Card("x", "T", "Scenario.", nursing_track.FAMILY_OET, "hard",
                              "cases/nursing/x.json", ("oet",), "relative", 5)
    assert nursing_track.card_meta(card) == "5 min · with a relative"
    assert nursing_track.card_description(card) == "5 min · with a relative — Scenario."
    bare = nursing_track.Card("y", "T", "Scenario.", "", "", "cases/nursing/y.json")
    assert nursing_track.card_meta(bare) == ""
    assert nursing_track.card_description(bare) == "Scenario."
    assert nursing_track.card_context_label(card, str.upper) == "OET role-play • HARD"


@pytest.mark.parametrize("counterpart,phrase", [
    ("physician", "with a doctor"),
    ("nurse", "with a nurse colleague"),
    ("interviewer", "with an interviewer"),
    ("patient", "with a patient"),
    ("pharmacist", "with a pharmacist"),
])
def test_counterpart_phrases(counterpart, phrase):
    assert nursing_track.counterpart_phrase(counterpart) == phrase


def test_filter_cards_combines_goal_and_task_and_task_chips_follow_the_goal():
    cards = nursing_track.load_cards()
    us_handover = nursing_track.filter_cards(cards, nursing_track.PATHWAY_US, nursing_track.FAMILY_HANDOVER)
    assert us_handover
    assert all("us" in c.pathways and c.task_family == nursing_track.FAMILY_HANDOVER for c in us_handover)
    assert nursing_track.filter_cards(cards) == cards
    # Changing goal narrows the task chips: the OET goal offers OET role-plays.
    assert nursing_track.FAMILY_OET in nursing_track.task_families_for(cards, nursing_track.PATHWAY_OET)
    assert nursing_track.task_families_for(cards) == nursing_track.ordered_task_families(
        c.task_family for c in cards
    )
    assert nursing_track.ordered_pathways(cards) == list(nursing_track.PATHWAYS)


def test_pathway_labels():
    assert nursing_track.pathway_label("oet") == "OET Nursing"
    assert nursing_track.pathway_label("us") == "US hospital (NCLEX-RN)"
    assert nursing_track.pathway_label("uk_au") == "UK · Australia · NZ"
    assert nursing_track.pathway_label("mars") == "mars"


def test_progress_summary_counts_only_listed_cases_and_appends_the_oet_estimate():
    cards = nursing_track.load_cards()
    first = cards[0]
    progress = {
        first.id: nursing_scorecard.CaseProgress(1, "ready", None, None, None),
        "not_a_listed_case": nursing_scorecard.CaseProgress(1, "ready", None, None, None),
    }
    assert nursing_track.progress_summary(cards, {}, None) == ""
    assert nursing_track.progress_summary(cards, progress, None) == f"Scenarios done: 1/{len(cards)}"
    assert nursing_track.progress_summary(cards, progress, 360) == (
        f"Scenarios done: 1/{len(cards)} · Recent OET estimate: B ≈360"
    )


def test_brief_copy_follows_the_case_type():
    oet = {"session_mode": "nursing", "station_minutes": 5, "team_brief": {"case_type": "oet_roleplay"}}
    assert nursing_track.brief_heading(oet) == "OET role-play card"
    assert "5-minute role-play" in nursing_track.brief_subtitle(oet)
    assert nursing_track.must_include_heading(oet) == "Tasks on your card (each one is scored)"

    interview = {"session_mode": "nursing", "team_brief": {"case_type": "interview"}}
    assert nursing_track.brief_heading(interview) == "Interview brief"
    assert nursing_track.must_include_heading(interview) == "What to show the interviewer"
    assert nursing_track.brief_subtitle(interview) == "Keep this brief open during the conversation."

    ward = {"session_mode": "nursing", "team_brief": {"case_type": "patient_case"}}
    assert nursing_track.brief_heading(ward) == "Nursing scenario brief"
    assert nursing_track.must_include_heading(ward) == "Tasks (each one is scored)"

    team = {"session_mode": "team_communication", "team_brief": {"case_type": "patient_case"}}
    assert nursing_track.brief_heading(team) == "Team handoff brief"
    assert nursing_track.must_include_heading(team) == "Include in your message"
    assert nursing_track.brief_heading({"team_brief": {"case_type": "skill_drill"}}) == "Communication skill drill"
    assert nursing_track.station_seconds(team) == 0


def test_the_track_flag_defaults_on_and_follows_config(monkeypatch):
    assert nursing_track.is_enabled() is True
    assert nursing_track.BETA is True
    monkeypatch.setattr(config, "NURSING_TRACK_ENABLED", False)
    assert nursing_track.is_enabled() is False


def test_the_strict_env_override_ignores_anything_but_true_or_false(monkeypatch):
    monkeypatch.setenv("MVT_NURSING_TRACK", "false")
    assert config._strict_bool_env("MVT_NURSING_TRACK", True) is False
    monkeypatch.setenv("MVT_NURSING_TRACK", "true")
    assert config._strict_bool_env("MVT_NURSING_TRACK", False) is True
    monkeypatch.setenv("MVT_NURSING_TRACK", "0")
    assert config._strict_bool_env("MVT_NURSING_TRACK", True) is True


# ── Scoring scope ───────────────────────────────────────────────────────────

def test_nursing_sessions_are_scoped_away_from_the_physician_rubric():
    prompt = _prompt(NURSING_CASES[0][1])
    assert "NURSING SCOPE SCORING NOTE" in prompt
    # The note's whole job: stop the clinical schema demanding a physician's output.
    assert "not a physician history-taking" in prompt
    assert "clinical_reasoning_score" in prompt


@pytest.mark.parametrize("name,case", NURSING_CASES, ids=CASE_IDS)
def test_the_assessment_contract_lists_the_brief_tasks_and_closes_the_prompt(name, case):
    case = dict(case)
    # An oversized block must not push the contract out of the prompt.
    case["custom_criteria_prose"] = "x" * 20_000
    eval_data = {"metrics": {"sbar_completeness": {"label": "SBAR", "anchors": {"80-100": "good"}}}}
    prompt = _prompt(case, eval_data)
    assert '"nursing_assessment"' in prompt, f"{name}: contract missing"
    first_task = case["team_brief"]["must_include"][0]
    assert first_task in prompt, f"{name}: contract must list the brief's own tasks"
    if nursing_track.framework_of(case) == nursing_track.FRAMEWORK_OET:
        assert '"information_giving"' in prompt, f"{name}: OET contract must ask for bands"
        assert "OET ROLE-PLAY NOTE" in prompt
    else:
        assert '"sbar_completeness" (SBAR)' in prompt, f"{name}: rubric contract must name the rubric's metrics"
    # The contract is the last thing in the prompt, and its key is on the
    # "return only these keys" list the schema instruction enforces.
    assert prompt.rstrip().endswith("Never invent quotes.")
    assert prompt.index("NURSING ASSESSMENT OUTPUT") > prompt.index("Return ONLY a valid JSON object")
    assert "nursing_assessment" in prompt[: prompt.index("NURSING ASSESSMENT OUTPUT")]


def test_live_rules_fit_the_counterpart():
    oet = nursing_track.live_role_play_rules("relative", nursing_track.FAMILY_OET)
    assert "NURSING ROLE-PLAY RULES" in oet
    assert "OET-style role-play" in oet, "OET personas must hold their worry until it is addressed"
    assert "one question at a time" in nursing_track.live_role_play_rules(
        "interviewer", nursing_track.FAMILY_INTERVIEW)
    assert "busy colleague" in nursing_track.live_role_play_rules(
        "physician", nursing_track.FAMILY_HANDOVER)
    lay = nursing_track.live_role_play_rules("patient", nursing_track.FAMILY_EDUCATION)
    assert "ask what it means" in lay, "a lay counterpart asks about unexplained jargon"
    for rules in (oet, lay):
        assert "correct the nurse's English" in rules


@pytest.mark.parametrize("name,case", NURSING_CASES, ids=CASE_IDS)
def test_the_live_persona_is_the_authored_one_plus_the_shared_rules(name, case):
    prompt = build_patient_prompt(case)
    assert prompt.startswith(case["persona_override"].strip())
    assert prompt.endswith(
        nursing_track.live_role_play_rules(case["counterpart"], case["nursing_task"])
    )
    # A free-form persona: none of the standard-patient scaffolding applies.
    assert "ENDING THE VISIT NATURALLY" not in prompt
    assert "HOW MUCH TO SAY" not in prompt


def test_other_modes_never_get_the_nursing_live_rules():
    prompt = build_patient_prompt({"patient_name": "Mr. Lee", "session_mode": "encounter"})
    assert "NURSING ROLE-PLAY RULES" not in prompt


def test_a_nursing_case_set_in_the_emergency_department_is_not_scored_as_a_physician_ed_encounter():
    case = {
        "session_mode": nursing_track.SESSION_MODE,
        "nursing_task": nursing_track.FAMILY_HANDOVER,
        "care_setting": "emergency_department",
    }
    assert "EMERGENCY ENCOUNTER SCORING NOTE" not in _prompt(case)
    assert "EMERGENCY ENCOUNTER SCORING NOTE" in _prompt({"care_setting": "emergency_department"})


def test_the_nursing_note_never_leaks_into_other_modes():
    prompt = _prompt({"session_mode": "encounter", "id": "cardio_1"})
    assert "NURSING SCOPE SCORING NOTE" not in prompt
    assert "nursing_assessment" not in prompt


def test_the_nursing_note_is_not_applied_to_everyday_scoring():
    # Belt and braces: everyday scoring has its own metric keys, and the nursing
    # note talks about clinical ones. If a case were ever both, everyday wins.
    case = {"session_mode": nursing_track.SESSION_MODE, "analysis_domain": "everyday"}
    prompt = _prompt(case)
    assert "NURSING SCOPE SCORING NOTE" not in prompt
    assert "NURSING ASSESSMENT OUTPUT" not in prompt


def test_scoring_note_picks_the_framework_mapping():
    oet = nursing_track.scoring_note({"nursing_task": nursing_track.FAMILY_OET})
    assert oet.startswith("\nNURSING SCOPE SCORING NOTE") and "OET ROLE-PLAY NOTE" in oet
    interview = nursing_track.scoring_note({"nursing_task": nursing_track.FAMILY_INTERVIEW})
    assert "NURSE JOB INTERVIEW NOTE" in interview and "OET ROLE-PLAY NOTE" not in interview
    ward = nursing_track.scoring_note({"nursing_task": nursing_track.FAMILY_BEDSIDE})
    assert ward == nursing_track.SCORING_NOTE
