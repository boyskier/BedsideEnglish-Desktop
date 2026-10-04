import json
from pathlib import Path

from app.analysis.prompt_builder import build_analysis_prompt, build_patient_prompt


def test_emergency_case_uses_emergency_department_persona():
    prompt = build_patient_prompt({
        "patient_name": "Mr. Adams", "age": 55, "gender": "male",
        "system": "emergency medicine", "care_setting": "emergency_department",
    })
    assert "presenting to the emergency department" in prompt


def test_analysis_marks_emergency_focus_and_only_viewed_dynamic_results_visible():
    case = {
        "id": "em_001", "system": "emergency medicine",
        "care_setting": "emergency_department", "eval_template": "emergency_encounter",
        "investigation_events": [{"id": "stat_ecg"}, {"id": "troponin"}],
        "learning_events": [{"event_type": "investigation_result_viewed", "event_id": "stat_ecg"}],
    }
    prompt = build_analysis_prompt([], case, {})
    assert "EMERGENCY ENCOUNTER SCORING NOTE" in prompt
    assert "INVESTIGATION VISIBILITY NOTE" in prompt
    assert '["stat_ecg"]' in prompt
    assert "unrevealed result" in prompt


def test_synced_emergency_inventory_uses_new_rubric():
    root = Path(__file__).resolve().parents[1]
    rubric = json.loads((root / "data" / "eval" / "emergency_encounter.json").read_text(encoding="utf-8"))
    assert rubric["name"].startswith("Emergency Encounter")
    for index in range(1, 46):
        case = json.loads((root / "data" / "cases" / "em" / f"em_{index:03}.json").read_text(encoding="utf-8"))
        assert case["eval_template"] == "emergency_encounter"
        assert case["care_setting"] == "emergency_department"
