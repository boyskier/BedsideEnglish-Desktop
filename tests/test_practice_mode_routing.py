"""Session-mode routing — port of the non-KMLE parts of Android's ``PracticeModeRoutingTest.kt``.

Not ported here: ``routesEveryComposedKoreanCpxCaseToTheCpxMode``, which composes
every Korean CPX case and belongs with the Korean CPX port's own tests; the
routing branch itself is covered below with a minimal marker.
"""
from __future__ import annotations

import json
import os

import config
from app.analysis import nursing_track
from app.analysis.practice_mode_routing import mode_for_generic_practice_case as route


def test_routes_custom_and_lounge_without_clinical_fallback():
    assert route("custom_case", "{}") == "custom"
    assert route("discussion", '{"system":"lounge"}') == "lounge"
    assert route("lounge_free_talk", '{"scenario_type":"free_talk"}') == "lounge"
    assert route("cardio_1", "{}") == "encounter"
    assert route("followup_1", '{"encounter_type":"follow_up"}') == "follow_up"
    assert route("consult_1", '{"session_mode":"team_communication"}') == "team_communication"
    assert route("present_1", '{"eval_template":"case_presentation"}') == "presentation"


def test_routes_every_nursing_case_to_the_nursing_mode():
    # Read from the shipped content rather than a fixed list, so a scenario added
    # later is covered the moment it lands. Storing its own mode is what gives
    # History a nursing filter and keeps the physician track's per-mode
    # statistics undiluted.
    folder = os.path.join(config.CASES_DIR, "nursing")
    names = [name for name in os.listdir(folder) if name.endswith(".json")]
    assert names, "data/cases/nursing must contain cases"
    for name in names:
        with open(os.path.join(folder, name), encoding="utf-8") as handle:
            text = handle.read()
        case = json.loads(text)
        assert route(case["id"], text) == nursing_track.SESSION_MODE, name
        # The parsed dict routes the same way as the file's text.
        assert route(case["id"], case) == nursing_track.SESSION_MODE, name


def test_routes_every_team_tab_case_to_team_communication():
    team_payload = '{"session_mode":"team_communication"}'
    for case_id in ("chart_sbar_acs", "handover_night_shift", "drill_register_switching",
                    "drill_speak_up", "drill_clarify_orders"):
        assert route(case_id, team_payload) == "team_communication"


def test_the_korean_cpx_marker_wins_over_encounter_shaped_fields():
    composed = {"id": "cardio_1", "system": "cardio", "eval_template": "history_taking",
                "session_mode": "kmle_cpx"}
    assert route("cardio_1", composed) == "kmle_cpx"
    try:
        from app.analysis import kmle_cpx
    except ImportError:
        return
    assert kmle_cpx.SESSION_MODE == "kmle_cpx"


def test_matching_is_case_insensitive_and_tolerates_spacing_and_bad_json():
    assert route("x", '{"SESSION_MODE"  :   "Nursing"}') == "nursing"
    assert route("x", 'not json but "session_mode":"nursing" appears') == "nursing"
    assert route("x", None) == "encounter"
    assert route(" CUSTOM_42 ", "{}") == "custom"
    assert route("x", '{"id":"custom_case"}') == "custom"
    assert route("x", '{"system":"presentation"}') == "presentation"
    assert route("x", '{"eval_template":"lounge"}') == "lounge"
    # Follow-up outranks a nursing/team marker, as in the Kotlin `when` order.
    assert route("x", '{"session_mode":"nursing","encounter_type":"follow_up"}') == "follow_up"
