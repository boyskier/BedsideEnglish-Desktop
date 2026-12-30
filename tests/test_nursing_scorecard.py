"""Nursing scorecard — port of Android's ``NursingScorecardTest.kt``.

The nursing verdict is computed in code from the model's per-criterion
judgements, so it must be stable, bounded, and honest about missing evidence.
These tests pin the OET conversion, the task alignment against the brief, the
verdict rules, and the History round trip.
"""
from __future__ import annotations

import copy
import json
import os

import config
from app.analysis import nursing_scorecard, nursing_track
from app.analysis.session_evaluation_mapper import to_analysis_dict, to_evaluation_result


def _oet_case() -> dict:
    return {
        "id": "nursing_oet_test",
        "session_mode": "nursing",
        "nursing_task": nursing_track.FAMILY_OET,
        "eval_template": "nursing_oet_roleplay",
        "counterpart": "relative",
        "team_brief": {"must_include": [
            "Find out what the mother already knows about the spacer",
            "Reassure her about the safety of the preventer inhaler",
            "Explain how to use the spacer step by step",
        ]},
    }


def _rubric_case() -> dict:
    return {
        "id": "nursing_rubric_test",
        "session_mode": "nursing",
        "nursing_task": nursing_track.FAMILY_HANDOVER,
        "eval_template": "nursing_sbar_escalation",
        "counterpart": "physician",
        "urgency": "urgent",
        "team_brief": {"must_include": [
            "Identify yourself, the ward, and the patient",
            "State the falling blood pressure trend",
            "Make a specific request with a time frame",
        ]},
    }


def _oet_bands(linguistic: int, clinical: int) -> dict:
    criteria = {}
    for key, _ in nursing_scorecard.OET_LINGUISTIC:
        criteria[key] = {"band": linguistic, "evidence": "e"}
    for key, _ in nursing_scorecard.OET_CLINICAL:
        criteria[key] = {"band": clinical, "evidence": "e"}
    return {"nursing_assessment": {"criteria": criteria}}


# A realistic learner monologue long enough to clear the minimum-words gate.
LONG_TRANSCRIPT = [
    ("patient", "Hello, I'm here about my son's inhaler."),
    ("doctor",
     "Hello, my name is Mina, I'm one of the practice nurses. What have you been told so far about the spacer? "
     "It sounds like you're really worried about the steroid part, and that's completely understandable. "
     "First I'd like to find out what you know, then I'll explain how the spacer works step by step. "
     "Just so I know I explained it clearly, can you tell me in your own words how you'll use it tonight? "
     "What questions do you have for me before we finish?"),
    ("patient", "I think I understand now, thank you."),
]


# ── OET conversion ──────────────────────────────────────────────────────────

def test_oet_scale_is_anchored_at_zero_grade_b_and_maximum():
    assert nursing_scorecard.oet_scaled_estimate(0) == 0
    assert nursing_scorecard.oet_scaled_estimate(nursing_scorecard.OET_B_ANCHOR_RAW) == 350
    assert nursing_scorecard.oet_scaled_estimate(nursing_scorecard.OET_RAW_MAX) == 500
    assert nursing_scorecard.OET_RAW_MAX == 39


def test_oet_scale_is_monotonic_bounded_and_in_steps_of_ten():
    previous = -1
    for raw in range(-5, 46):
        scaled = nursing_scorecard.oet_scaled_estimate(raw)
        assert scaled >= previous, f"scaled must never decrease ({raw} -> {scaled})"
        assert 0 <= scaled <= 500
        assert scaled % 10 == 0, "OET reports in steps of 10"
        previous = scaled


def test_oet_scale_rounds_half_up_like_kotlin():
    # raw 2 -> 25.0 -> 2.5 tens: Kotlin's roundToInt gives 3 (30); Python's
    # banker's round() would give 2 (20).
    assert nursing_scorecard.oet_scaled_estimate(2) == 30
    assert nursing_scorecard.oet_scaled_estimate(6) == 80
    assert nursing_scorecard.oet_scaled_estimate(10) == 130


def test_oet_grade_bands_match_the_published_boundaries():
    assert nursing_scorecard.oet_grade(450) == "A"
    assert nursing_scorecard.oet_grade(440) == "B"
    assert nursing_scorecard.oet_grade(350) == "B"
    assert nursing_scorecard.oet_grade(340) == "C+"
    assert nursing_scorecard.oet_grade(300) == "C+"
    assert nursing_scorecard.oet_grade(290) == "C"
    assert nursing_scorecard.oet_grade(200) == "C"
    assert nursing_scorecard.oet_grade(190) == "D"
    assert nursing_scorecard.oet_grade(90) == "E"


def test_a_solid_four_and_two_performance_is_not_yet_grade_b():
    # 4×4 + 5×2 = 26 raw, two below the conservative B anchor: the app must not flatter this.
    card = nursing_scorecard.build(_oet_case(), _oet_bands(4, 2), LONG_TRANSCRIPT)
    assert card.oet.raw == 26
    assert card.oet.scaled < 350, f"26/39 must estimate below 350, was {card.oet.scaled}"
    assert not card.oet.meets_grade_b


def test_a_five_and_two_performance_reaches_grade_b():
    # 5×4 + 2×5 = 30 raw: consistently good language with competent clinical communication.
    card = nursing_scorecard.build(_oet_case(), _oet_bands(5, 2), LONG_TRANSCRIPT)
    assert card.oet.meets_grade_b
    assert card.oet.grade == "B"
    assert card.verdict.level == "ready"


def test_only_a_near_ceiling_performance_is_grade_a():
    assert nursing_scorecard.build(_oet_case(), _oet_bands(5, 3), LONG_TRANSCRIPT).oet.grade == "A"
    assert nursing_scorecard.build(_oet_case(), _oet_bands(5, 2), LONG_TRANSCRIPT).oet.grade == "B"


def test_bands_outside_their_range_are_clamped_not_trusted():
    card = nursing_scorecard.build(_oet_case(), _oet_bands(9, 7), LONG_TRANSCRIPT)
    assert card.oet.raw == nursing_scorecard.OET_RAW_MAX
    for criterion in card.criteria:
        assert criterion.score <= criterion.max


def test_a_missing_criterion_means_no_estimate_rather_than_a_low_one():
    analysis = _oet_bands(5, 2)
    del analysis["nursing_assessment"]["criteria"]["information_giving"]
    card = nursing_scorecard.build(_oet_case(), analysis, LONG_TRANSCRIPT)
    assert card.oet is None, "a partial sum would read as a failing grade"
    assert card.verdict.level == "unscored"


def test_bands_given_as_strings_or_bare_numbers_still_parse():
    criteria = {}
    for key, _ in nursing_scorecard.OET_LINGUISTIC:
        criteria[key] = "5/6"
    for key, _ in nursing_scorecard.OET_CLINICAL:
        criteria[key] = 2
    card = nursing_scorecard.build(
        _oet_case(), {"nursing_assessment": {"criteria": criteria}}, LONG_TRANSCRIPT
    )
    assert card.oet.raw == 30


def test_a_boolean_is_not_a_band():
    analysis = _oet_bands(5, 2)
    analysis["nursing_assessment"]["criteria"]["fluency"] = True
    card = nursing_scorecard.build(_oet_case(), analysis, LONG_TRANSCRIPT)
    assert card.oet is None


def test_the_weakest_criteria_are_named():
    analysis = _oet_bands(5, 3)
    analysis["nursing_assessment"]["criteria"]["providing_structure"] = {"band": 1}
    card = nursing_scorecard.build(_oet_case(), analysis, LONG_TRANSCRIPT)
    assert card.oet.weakest == ("Providing structure",)


# ── Tasks from the brief ────────────────────────────────────────────────────

def test_the_brief_is_the_authority_on_what_the_tasks_are():
    returned = [
        {"item": "Explain how to use the spacer step by step", "status": "done"},
        {"item": "Find out what the mother already knows about the spacer", "status": "missed"},
    ]
    items = nursing_scorecard.task_items(
        [
            "Find out what the mother already knows about the spacer",
            "Reassure her about the safety of the preventer inhaler",
            "Explain how to use the spacer step by step",
        ],
        returned,
    )
    assert len(items) == 3
    assert items[0].status == "missed"
    assert items[1].status == "unknown", "a task the model skipped is unknown, not missed"
    assert items[2].status == "done"


def test_without_a_brief_the_models_own_items_are_shown():
    items = nursing_scorecard.task_items([], [
        {"item": " Greet the patient ", "status": "yes", "evidence": " hello "},
        {"item": "", "status": "done"},
        "not an object",
    ])
    assert items == [nursing_scorecard.TaskItem("Greet the patient", "done", "hello")]


def test_status_synonyms_normalise():
    assert nursing_scorecard.normalize_status("Passed") == "done"
    assert nursing_scorecard.normalize_status("partially") == "partial"
    assert nursing_scorecard.normalize_status("not done") == "missed"
    assert nursing_scorecard.normalize_status("maybe?") == "unknown"


def test_task_completion_counts_partial_as_half_and_ignores_unknown():
    analysis = _oet_bands(5, 3)
    analysis["nursing_assessment"]["task_items"] = [
        {"item": "Find out what the mother already knows about the spacer", "status": "done"},
        {"item": "Reassure her about the safety of the preventer inhaler", "status": "partial"},
    ]
    card = nursing_scorecard.build(_oet_case(), analysis, LONG_TRANSCRIPT)
    assert abs(card.task_completion - 0.75) < 1e-9


# ── Verdict ─────────────────────────────────────────────────────────────────

def test_a_critical_safety_flag_overrides_any_score():
    analysis = _oet_bands(6, 3)
    analysis["nursing_assessment"]["safety_flags"] = [
        {"issue": "Told the parent to double the dose", "severity": "critical"}
    ]
    card = nursing_scorecard.build(_oet_case(), analysis, LONG_TRANSCRIPT)
    assert card.verdict.level == "not_yet"


def test_safety_flags_are_normalised_sorted_and_capped():
    analysis = _oet_bands(6, 3)
    analysis["nursing_assessment"]["safety_flags"] = (
        [{"issue": f"minor {i}", "severity": "low"} for i in range(5)]
        + [{"issue": "moderate one", "severity": "Moderate"},
           {"issue": "high one", "severity": "HIGH", "quote": " q "},
           {"issue": "   ", "severity": "critical"}]
    )
    card = nursing_scorecard.build(_oet_case(), analysis, LONG_TRANSCRIPT)
    assert [flag.severity for flag in card.safety_flags] == ["critical", "major", "minor", "minor", "minor"]
    assert card.safety_flags[0] == nursing_scorecard.SafetyFlag("high one", "critical", "q")


def test_line_upgrades_need_a_better_line_and_stop_at_three():
    analysis = _oet_bands(6, 3)
    analysis["nursing_assessment"]["line_upgrades"] = (
        [{"original": "x", "better": "", "why": "skipped"}]
        + [{"original": f"o{i}", "better": f"b{i}", "why": "w"} for i in range(4)]
    )
    card = nursing_scorecard.build(_oet_case(), analysis, LONG_TRANSCRIPT)
    assert [up.better for up in card.upgrades] == ["b0", "b1", "b2"]


def test_a_too_short_session_gets_no_verdict():
    card = nursing_scorecard.build(_oet_case(), _oet_bands(6, 3), [("doctor", "Hello, I'm the nurse.")])
    assert card.verdict.level == "too_short"


def test_rubric_verdict_blends_criteria_with_task_completion():
    assessment = {
        "criteria": {
            "sbar_completeness": {"score": 90, "evidence": "clear SBAR"},
            "clinical_urgency": {"score": 85},
        },
        "task_items": [
            {"item": "Identify yourself, the ward, and the patient", "status": "done"},
            {"item": "State the falling blood pressure trend", "status": "done"},
            {"item": "Make a specific request with a time frame", "status": "done"},
        ],
    }
    card = nursing_scorecard.build(_rubric_case(), {"nursing_assessment": assessment}, LONG_TRANSCRIPT)
    assert card.oet is None, "rubric sessions carry no OET estimate"
    assert len(card.criteria) == 2
    assert card.verdict.level == "ready"
    # Sorted by key, labelled by humanizing the key when the model gave no label.
    assert [c.key for c in card.criteria] == ["clinical_urgency", "sbar_completeness"]
    assert [c.label for c in card.criteria] == ["Clinical urgency", "Sbar completeness"]


def test_rubric_scores_on_a_ten_point_scale_are_scaled_up():
    assessment = {"criteria": {"sbar_completeness": 7}}
    card = nursing_scorecard.build(_rubric_case(), {"nursing_assessment": assessment}, LONG_TRANSCRIPT)
    assert len(card.criteria) == 1
    assert abs(card.criteria[0].score - 70.0) < 1e-9


def test_rubric_scores_accept_percent_and_fraction_strings():
    assessment = {"criteria": {"a": "85%", "b": "8/10", "c": "n/a", "d": {"score": "150", "label": "Named"}}}
    card = nursing_scorecard.build(_rubric_case(), {"nursing_assessment": assessment}, LONG_TRANSCRIPT)
    assert [(c.key, c.score, c.label) for c in card.criteria] == [
        ("a", 85.0, "A"), ("b", 80.0, "B"), ("d", 100.0, "Named"),
    ]


# ── Degradation and round trip ──────────────────────────────────────────────

def test_non_nursing_cases_produce_no_card():
    assert nursing_scorecard.build('{"session_mode":"encounter"}', {}, LONG_TRANSCRIPT) is None
    assert nursing_scorecard.build_json('{"id":"cardio_1"}', "{}", LONG_TRANSCRIPT) == "{}"
    assert nursing_scorecard.build_json("not json", "{}", LONG_TRANSCRIPT) == "{}"
    assert nursing_scorecard.build_json(None, None, []) == "{}"


def test_a_missing_assessment_still_shows_the_brief_and_the_deterministic_checks():
    card = nursing_scorecard.build(_oet_case(), {}, LONG_TRANSCRIPT)
    assert len(card.task_items) == 3
    assert all(item.status == "unknown" for item in card.task_items)
    assert card.signals.checks, "deterministic checks need no model"
    assert card.task_completion is None
    assert nursing_scorecard.build(_oet_case(), None, LONG_TRANSCRIPT) is not None


def test_the_history_rebuild_matches_the_live_card():
    analysis = _oet_bands(5, 2)
    live = json.dumps(
        nursing_scorecard.to_json(nursing_scorecard.build(_oet_case(), analysis, LONG_TRANSCRIPT)),
        ensure_ascii=False,
    )
    history = nursing_scorecard.build_json(
        json.dumps(_oet_case()), "```json\n" + json.dumps(analysis) + "\n```", LONG_TRANSCRIPT
    )
    assert live == history
    parsed = json.loads(history)
    assert parsed["framework"] == "oet"
    assert isinstance(parsed.get("oet"), dict)
    assert list(parsed) == [
        "framework", "task_family", "counterpart", "learner_words", "criteria", "oet",
        "task_items", "task_completion", "safety_flags", "line_upgrades", "checks",
        "jargon", "talk_share", "verdict",
    ]
    assert parsed["oet"]["meets_b"] is True


def test_every_shipped_oet_case_resolves_to_the_oet_framework():
    folder = os.path.join(config.CASES_DIR, "nursing")
    oet_cases = []
    for name in os.listdir(folder):
        if name.endswith(".json"):
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                case = json.load(handle)
            if case.get("nursing_task") == nursing_track.FAMILY_OET:
                oet_cases.append(case)
    assert oet_cases, "expected shipped OET role-plays"
    for case in oet_cases:
        assert nursing_track.framework_of(case) == nursing_track.FRAMEWORK_OET
        assert case.get("station_minutes") == 5


# ── Progress ────────────────────────────────────────────────────────────────

def test_progress_tracks_attempts_last_result_and_best_oet_score():
    weak = nursing_scorecard.build_json(_oet_case(), _oet_bands(4, 1), LONG_TRANSCRIPT)
    strong = nursing_scorecard.build_json(_oet_case(), _oet_bands(5, 2), LONG_TRANSCRIPT)
    attempts = [
        nursing_scorecard.Attempt("nursing_oet_test", "2026-09-02T10:00:00", strong),
        nursing_scorecard.Attempt("nursing_oet_test", "2026-09-01T10:00:00", weak),
        nursing_scorecard.Attempt("", "2026-09-03T10:00:00", strong),
    ]
    progress = nursing_scorecard.progress_by_case(attempts)
    assert set(progress) == {"nursing_oet_test"}, "attempts without a case id are ignored"
    p = progress["nursing_oet_test"]
    assert p.attempts == 2
    assert p.last_oet_grade == "B", "the latest attempt is the last one by time, not list order"
    assert p.last_oet_scaled == p.best_oet_scaled
    assert nursing_scorecard.progress_label(p).startswith("Done ×2 · last: OET B")


def test_progress_labels_for_rubric_sessions_use_the_verdict_level():
    label = nursing_scorecard.progress_label
    assert label(nursing_scorecard.CaseProgress(1, "ready", None, None, None)) == "Done ×1 · last: ready"
    assert label(nursing_scorecard.CaseProgress(3, "close", None, None, None)) == "Done ×3 · last: nearly there"
    assert label(nursing_scorecard.CaseProgress(1, "not_yet", None, None, None)) == "Done ×1 · last: not yet"
    assert label(nursing_scorecard.CaseProgress(1, "too_short", None, None, None)) == "Done ×1 · last: too short"
    assert label(nursing_scorecard.CaseProgress(2, "unscored", None, None, None)) == "Done ×2"


def test_a_recent_oet_estimate_needs_more_than_one_role_play():
    strong = nursing_scorecard.build_json(_oet_case(), _oet_bands(5, 2), LONG_TRANSCRIPT)
    one = [nursing_scorecard.Attempt("a", "2026-09-01", strong)]
    assert nursing_scorecard.recent_oet_estimate(one) is None
    two = one + [nursing_scorecard.Attempt("b", "2026-09-02", strong)]
    estimate = nursing_scorecard.recent_oet_estimate(two)
    assert estimate >= 350
    assert estimate % 10 == 0


def test_stored_transcripts_parse_into_role_pairs():
    pairs = nursing_scorecard.transcript_pairs(
        '[{"role":"doctor","text":"Hi"},{"role":"patient","text":"Hello"}]'
    )
    assert pairs == [("doctor", "Hi"), ("patient", "Hello")]
    assert nursing_scorecard.transcript_pairs("garbage") == []
    assert nursing_scorecard.transcript_pairs(None) == []
    assert nursing_scorecard.transcript_pairs([{"role": "user", "text": "x"}, 3]) == [("user", "x")]


# ── Desktop session-row adapters ────────────────────────────────────────────

def _session_row(case: dict, analysis: dict | None, mode: str = "nursing", **extra) -> dict:
    transcript = [{"turn_index": i, "role": "user" if role == "doctor" else "patient", "text": text}
                  for i, (role, text) in enumerate(LONG_TRANSCRIPT)]
    row = {
        "id": 1,
        "mode": mode,
        "analysis_domain": "clinical",
        "case_id": case.get("id"),
        "created_at": "2026-10-01T09:00:00",
        "raw_case_json": json.dumps(case),
        # Desktop: raw_eval_json is the eval TEMPLATE, the response is raw_claude_response.
        "raw_eval_json": json.dumps({"name": "Nursing OET", "metrics": {}}),
        "raw_claude_response": json.dumps(analysis) if analysis is not None else None,
        "raw_transcript": json.dumps(transcript),
    }
    row.update(extra)
    return row


def test_card_for_session_rebuilds_from_the_desktop_columns():
    row = _session_row(_oet_case(), _oet_bands(5, 2))
    card = nursing_scorecard.card_for_session(row)
    assert card["framework"] == "oet"
    assert card["oet"]["grade"] == "B"
    assert card["verdict"]["level"] == "ready"
    # Passing the live analysis dict gives the identical card.
    assert nursing_scorecard.card_for_session(row, _oet_bands(5, 2)) == card


def test_card_for_session_is_empty_when_it_should_not_be_drawn():
    assert nursing_scorecard.card_for_session(_session_row({"id": "cardio_1"}, {})) == {}
    everyday = _session_row(_oet_case(), _oet_bands(5, 2), analysis_domain="everyday")
    assert nursing_scorecard.card_for_session(everyday) == {}
    locked = dict(_oet_bands(5, 2), _locked=True)
    assert nursing_scorecard.card_for_session(_session_row(_oet_case(), locked)) == {}
    assert nursing_scorecard.card_for_session(None) == {}


def test_card_for_session_degrades_without_a_stored_response():
    card = nursing_scorecard.card_for_session(_session_row(_oet_case(), None))
    assert card["verdict"]["level"] == "unscored"
    assert [item["status"] for item in card["task_items"]] == ["unknown"] * 3
    assert card["checks"]


def test_an_android_shaped_row_keeps_its_card():
    # Android stores the analysis response in raw_eval_json.
    row = _session_row(_oet_case(), None, raw_eval_json=json.dumps(_oet_bands(5, 2)))
    assert nursing_scorecard.card_for_session(row)["oet"]["grade"] == "B"


def test_attempts_come_only_from_nursing_sessions_with_a_case_id():
    sessions = [
        _session_row(_oet_case(), _oet_bands(5, 2), created_at="2026-10-02T09:00:00"),
        _session_row(_oet_case(), _oet_bands(4, 1), created_at="2026-10-01T09:00:00"),
        _session_row(_oet_case(), _oet_bands(5, 2), mode="encounter"),
        _session_row(dict(_oet_case(), id=""), _oet_bands(5, 2)),
        None,
    ]
    attempts = nursing_scorecard.attempts_from_sessions(sessions)
    assert len(attempts) == 2
    progress = nursing_scorecard.progress_by_case(attempts)["nursing_oet_test"]
    assert progress.attempts == 2
    assert progress.last_oet_grade == "B"
    assert nursing_scorecard.recent_oet_estimate(attempts) is not None
    assert nursing_scorecard.attempts_from_sessions(None) == []


def test_history_reconstruction_carries_the_nursing_card():
    row = _session_row(_oet_case(), _oet_bands(5, 2))
    result = to_evaluation_result(row)
    assert json.loads(result["nursing_scorecard_json"])["oet"]["grade"] == "B"
    assert to_analysis_dict(row)["nursing_scorecard"]["framework"] == "oet"

    plain = _session_row({"id": "cardio_1"}, {})
    assert to_evaluation_result(plain)["nursing_scorecard_json"] == "{}"
    assert to_analysis_dict(plain)["nursing_scorecard"] == {}

    everyday = copy.deepcopy(row)
    everyday["analysis_domain"] = "everyday"
    assert to_evaluation_result(everyday)["nursing_scorecard_json"] == "{}"


def test_score_groups_relabel_the_five_stored_scores():
    keys = [key for _, rows in nursing_scorecard.SCORE_GROUPS for _, key in rows]
    assert sorted(keys) == ["clinical_reasoning", "fluency", "grammar", "medical_accuracy", "professionalism"]
