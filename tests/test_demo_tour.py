"""Unit tests for app.analysis.demo_tour (R2-7 — the flow had zero coverage)."""
import json

import pytest

from app.analysis import demo_tour


@pytest.fixture()
def tmp_db(monkeypatch, tmp_path):
    """Patch config.DB_PATH to a fresh temp DB so settings read/write in
    isolation, matching the pattern used by test_confidence_trend.py."""
    db_path = str(tmp_path / "demo_tour_test.db")
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", db_path)

    from app.db.database import init_db
    init_db()
    yield db_path


def test_get_completed_demo_cases_defaults_empty(tmp_db):
    assert demo_tour.get_completed_demo_cases() == []


def test_get_completed_demo_cases_handles_malformed_json(tmp_db):
    from app.db import queries
    queries.set_setting("demo_cases_completed", "{not valid json")
    assert demo_tour.get_completed_demo_cases() == []


def test_get_completed_demo_cases_handles_non_list_json(tmp_db):
    from app.db import queries
    queries.set_setting("demo_cases_completed", json.dumps({"a": 1}))
    assert demo_tour.get_completed_demo_cases() == []


def test_mark_demo_case_completed_appends_once(tmp_db):
    demo_tour.mark_demo_case_completed("chest_pain")
    demo_tour.mark_demo_case_completed("chest_pain")  # idempotent
    assert demo_tour.get_completed_demo_cases() == ["chest_pain"]


def test_mark_demo_case_completed_ignores_falsy_id(tmp_db):
    demo_tour.mark_demo_case_completed(None)
    demo_tour.mark_demo_case_completed("")
    assert demo_tour.get_completed_demo_cases() == []


def test_tour_progress_counts_only_known_ids(tmp_db):
    demo_tour.mark_demo_case_completed("chest_pain")
    demo_tour.mark_demo_case_completed("dyspnea")
    done, total = demo_tour.tour_progress()
    assert (done, total) == (2, 3)


def test_tour_progress_clamps_stale_ids(tmp_db):
    """A stale/corrupted id (e.g. from a removed demo case, or hand-edited
    settings) must not inflate progress past the real tour length."""
    from app.db import queries
    queries.set_setting(
        "demo_cases_completed",
        json.dumps(["chest_pain", "dyspnea", "abdominal_pain", "no_such_case"]),
    )
    done, total = demo_tour.tour_progress()
    assert (done, total) == (3, 3)


def test_is_tour_complete_false_until_all_three(tmp_db):
    assert demo_tour.is_tour_complete() is False
    demo_tour.mark_demo_case_completed("chest_pain")
    demo_tour.mark_demo_case_completed("dyspnea")
    assert demo_tour.is_tour_complete() is False
    demo_tour.mark_demo_case_completed("abdominal_pain")
    assert demo_tour.is_tour_complete() is True


def test_get_first_unseen_demo_case_id_progresses_in_order(tmp_db):
    assert demo_tour.get_first_unseen_demo_case_id() == "chest_pain"
    demo_tour.mark_demo_case_completed("chest_pain")
    assert demo_tour.get_first_unseen_demo_case_id() == "dyspnea"
    demo_tour.mark_demo_case_completed("dyspnea")
    assert demo_tour.get_first_unseen_demo_case_id() == "abdominal_pain"


def test_get_first_unseen_demo_case_id_defaults_to_last_when_complete(tmp_db):
    demo_tour.mark_demo_case_completed("chest_pain")
    demo_tour.mark_demo_case_completed("dyspnea")
    demo_tour.mark_demo_case_completed("abdominal_pain")
    assert demo_tour.get_first_unseen_demo_case_id() == "abdominal_pain"


def test_should_auto_show_decision_true_by_default(tmp_db):
    assert demo_tour.should_auto_show_decision() is True


def test_should_auto_show_decision_blocked_after_decide_later_today(tmp_db):
    demo_tour.mark_decision_shown("C")
    assert demo_tour.should_auto_show_decision() is False


def test_should_auto_show_decision_not_blocked_by_other_choices(tmp_db):
    demo_tour.mark_decision_shown("A")
    assert demo_tour.should_auto_show_decision() is True
    demo_tour.mark_decision_shown("B")
    assert demo_tour.should_auto_show_decision() is True


def test_should_auto_show_decision_ignores_a_stale_date(tmp_db, monkeypatch):
    from app.db import queries
    queries.set_setting("demo_decision_last_shown", "2000-01-01")
    queries.set_setting("demo_decision_last_choice", "C")
    assert demo_tour.should_auto_show_decision() is True


def test_demo_case_patient_file_covers_every_demo_case(tmp_db):
    """Every scripted patient must resolve to a real (system, case_id) pair
    (R2-2) — a missing entry would silently fall back to an unrelated
    default elsewhere and reintroduce the patient-identity mismatch bug."""
    from app.voice.mock_client import DEMO_CASES
    for case in DEMO_CASES:
        assert case["id"] in demo_tour.DEMO_CASE_PATIENT_FILE


def test_select_real_case_for_demo_calls_select_case(tmp_db):
    calls = []

    class _Tab:
        def select_case(self, system, case_id):
            calls.append((system, case_id))

    demo_tour.select_real_case_for_demo(_Tab(), "chest_pain")
    assert calls == [("cardio", "cardio_001")]


def test_select_real_case_for_demo_noop_without_select_case(tmp_db):
    class _Tab:
        pass

    demo_tour.select_real_case_for_demo(_Tab(), "chest_pain")  # must not raise


def test_select_real_case_for_demo_noop_for_unknown_case_id(tmp_db):
    calls = []

    class _Tab:
        def select_case(self, system, case_id):
            calls.append((system, case_id))

    demo_tour.select_real_case_for_demo(_Tab(), "not_a_real_demo_case")
    assert calls == []


def test_tour_recap_stats_returns_zeros_when_no_sessions(tmp_db):
    recap = demo_tour.tour_recap_stats()
    assert recap == {"sessions": 0, "words": 0, "minutes": 0}
