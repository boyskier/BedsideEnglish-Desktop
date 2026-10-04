import json


def _survival_row(**overrides):
    row = {
        "mode": "survival",
        "raw_case_json": json.dumps({"survival_mode": True}),
        "created_at": "2026-06-24T00:00:00",
        "raw_claude_response": json.dumps({
            "overall_scores": {
                "grammar": 2.0,
                "medical_accuracy": 1.0,
                "clinical_reasoning": 1.5,
                "fluency": 2.5,
            }
        }),
        "grammar_score": 2.0,
        "medical_accuracy_score": 1.0,
        "clinical_reasoning_score": 1.5,
        "professionalism_score": 2.0,
        "fluency_score": 2.5,
    }
    row.update(overrides)
    return row


def _clinical_row(**overrides):
    row = {
        "mode": "encounter",
        "raw_case_json": json.dumps({"id": "cardio_001"}),
        "created_at": "2026-06-25T00:00:00",
        "raw_claude_response": json.dumps({"overall_scores": {"medical_accuracy": 9.0}}),
        "grammar_score": 9.0,
        "medical_accuracy_score": 9.0,
        "clinical_reasoning_score": 9.0,
        "professionalism_score": 9.0,
        "fluency_score": 9.0,
    }
    row.update(overrides)
    return row


def test_legacy_survival_scores_normalize_only_in_everyday_namespace():
    from app.analysis.score_domains import normalize_survival_scores

    scores = normalize_survival_scores({
        "grammar": 7.0,
        "medical_accuracy": 8.0,
        "clinical_reasoning": 6.0,
        "fluency": 7.5,
    })
    assert scores == {
        "naturalness": 7.0,
        "interaction": 8.0,
        "comprehension_repair": 6.0,
        "fluency": 7.5,
    }
    assert "medical_accuracy" not in scores


def test_lounge_is_everyday_and_not_a_clinical_analytics_row():
    from app.analysis.score_domains import (
        clinical_sessions,
        is_everyday_case,
        is_everyday_session,
    )

    lounge = {
        "mode": "lounge",
        "raw_case_json": json.dumps({"id": "lounge_watercooler", "system": "lounge"}),
    }
    assert is_everyday_case({"id": "lounge_watercooler", "system": "lounge"})
    assert is_everyday_session(lounge)
    assert clinical_sessions([lounge, _clinical_row()]) == [_clinical_row()]


def test_lounge_analysis_prompt_uses_everyday_domain():
    from app.analysis.prompt_builder import build_analysis_prompt

    prompt = build_analysis_prompt(
        [{"turn_index": 0, "role": "user", "text": "I see your point."}],
        {"id": "lounge_devils_advocate", "system": "lounge"},
        {"output_sections": ["scores", "summary"], "metrics": {
            "interaction": {"label": "Interaction", "anchors": {}},
        }},
    )
    assert "EVERYDAY SESSION CONTEXT" in prompt
    assert "EVERYDAY ENGLISH NOTE" in prompt
    assert "medical education evaluator" not in prompt


def test_survival_scores_cannot_change_clinical_daily_mission():
    from datetime import date

    from app.analysis.daily_mission import build_daily_mission

    # Pinned date: the fallback rotation is keyed on the calendar day, and one
    # slot in five is the plain-language drill for reasons unrelated to scores.
    mission = build_daily_mission([_survival_row(), _clinical_row()], due_count=0,
                                  today=date(2026, 10, 1))
    assert mission.get("weakest_metric") not in {"medical_accuracy", "clinical_reasoning"}
    assert mission.get("route", {}).get("case_id") not in {
        "drill_plain_language", "drill_register_switching"
    }


def test_survival_rows_do_not_count_in_clinical_roadmap_or_progress():
    from app.analysis.learning_roadmap import build_us_clinical_english_roadmap
    from app.analysis.progress_report import build_progress_report

    cards = build_us_clinical_english_roadmap([_survival_row(), _clinical_row()])
    assert cards
    assert all(card["total_sessions"] == 1 for card in cards)

    report = build_progress_report([_survival_row(), _clinical_row()])
    assert report["session_count"] == 1


def test_survival_rows_do_not_create_clinical_diagnostic_profile():
    from app.analysis.diagnostic import build_diagnostic_profile

    profile = build_diagnostic_profile([_survival_row()])
    assert profile["has_profile"] is False


def test_everyday_intelligibility_avoids_clinical_coaching():
    from app.analysis.intelligibility import compute_intelligibility_metrics

    transcript = [{
        "role": "user",
        "text": "I am not sure which one is mine so could you say the name again please? " * 8,
    }]
    result = compute_intelligibility_metrics(transcript, mode="survival")
    coaching = " ".join(result["coaching"]).lower()
    assert "patient" not in coaching
    assert "jargon" not in coaching
    assert "to summarize" not in coaching
    assert "clinical" not in result["principle"].lower()


def test_everyday_score_reliability_uses_no_exam_or_pass_language():
    from app.analysis.scoring_calibration import build_score_reliability

    result = build_score_reliability(
        {"overall_scores": {"naturalness": 7.5, "interaction": 7.0}},
        [{"role": "user", "text": "That works for me, thanks."}] * 20,
        case_data={"id": "mailroom", "survival_mode": True},
    )
    joined = f"{result['practice_band']} {result['notice']}".lower()
    assert "pass" not in joined
    assert "oet" not in joined
    assert "osce" not in joined
    assert result["confidence"] in {"medium", "high"}
