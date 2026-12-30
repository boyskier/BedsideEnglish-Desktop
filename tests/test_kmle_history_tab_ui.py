"""기록: only CPX rows, the same card as at the end of the station, re-grading, deleting."""
from __future__ import annotations

import json

import pytest

from app.analysis import kmle_cpx, kmle_cpx_scorecard, kmle_session
from app.db import kmle_queries, queries
from app.ui import kmle_grading
from tests.kmle_ui_support import cpx, home, pump, run_station  # noqa: F401


@pytest.fixture
def history(cpx):
    from app.ui.kmle_history_tab import KmleHistoryTab

    tab = KmleHistoryTab(cpx.notebook, dev_mode=True)
    cpx.notebook.add(tab.frame, text="기록")
    cpx.root.update()
    return tab


def _english_session() -> int:
    session_id = queries.create_session(
        mode="encounter", case_name="Chest pain", case_id="cardio_001", eval_template="encounter",
        voice_backend="mock", raw_case_json={"id": "cardio_001"}, raw_eval_json=None,
    )
    queries.append_turn(session_id, {"role": "user", "text": "Hello, what brings you in?"})
    queries.finalize_session(session_id, 120, {
        "summary_feedback": "ok", "overall_scores": {"grammar": 80.0},
    })
    return session_id


def test_history_lists_only_cpx_rows_and_rebuilds_the_same_card(cpx, home, history):
    english_id = _english_session()
    run_station(cpx, home)
    shown = home.result_view.result
    history.refresh()

    assert [row["id"] for row in history.rows] == [shown.session_id]
    assert not history.tree.exists(str(english_id))
    assert history.tree.item(str(shown.session_id), "text") == shown.case_name
    assert history.tree.set(str(shown.session_id), "score") == f"{shown.scorecard.overall}점"

    history.select(shown.session_id)
    assert history.result_view.result.scorecard == shown.scorecard
    assert history.result_view.result.exam_review == shown.exam_review
    assert not history.can_grade(shown.session_id)  # already graded


def test_history_is_empty_of_english_sessions(cpx, history):
    _english_session()
    history.refresh()
    assert history.rows == [] and history.tree.get_children("") == ()
    assert history.result_view.result is None


def test_dispute_from_history_updates_the_row_and_the_list(cpx, home, history):
    run_station(cpx, home)
    session_id = home.result_view.result.session_id
    history.refresh()
    history.select(session_id)
    card = history.result_view.result.scorecard
    missed = next(it for s in card.sections for it in s.items if it.status == kmle_cpx.STATUS_MISSED)

    history.result_view.override(missed.key, kmle_cpx.STATUS_DONE)

    stored = json.loads(queries.get_session(session_id)["raw_eval_json"])
    assert stored[kmle_cpx_scorecard.OVERRIDES_KEY] == {missed.key: kmle_cpx.STATUS_DONE}
    corrected = history.result_view.result.scorecard
    assert corrected.overall >= card.overall
    assert history.tree.set(str(session_id), "score") == f"{corrected.overall}점"
    assert history.scores[session_id] == corrected.overall


def test_failed_row_is_graded_again_from_history(cpx, home, history, monkeypatch):
    real = kmle_grading.make_grader

    def failing(session, turns, **_kw):
        def evaluate(_system, _user):
            raise RuntimeError("provider is down")
        return kmle_grading.Grader(evaluate, backend="gemini")

    monkeypatch.setattr(kmle_grading, "make_grader", failing)
    run_station(cpx, home, expect_page="home")
    monkeypatch.setattr(kmle_grading, "make_grader", real)

    history.refresh()
    session_id = history.rows[0]["id"]
    assert history.tree.set(str(session_id), "score") == "미채점"
    history.select(session_id)
    assert history.can_grade(session_id)
    assert history.result_view.result.scorecard.locked
    assert str(history._grade_button["state"]) == "normal"

    history.grade_selected()
    assert session_id in history.grading_ids
    assert history.tree.set(str(session_id), "score") == "채점 중…"
    assert pump(cpx.root, lambda: not history.grading_ids)

    row = queries.get_session(session_id)
    assert row["end_reason"] == "completed"
    score = kmle_session.stored_overall(row)
    assert score is not None
    assert history.tree.set(str(session_id), "score") == f"{score}점"
    assert not history.result_view.result.scorecard.locked
    assert not history.can_grade(session_id)


def test_regrade_failure_leaves_the_row_ungraded_and_says_why(cpx, home, history, monkeypatch):
    def failing(session, turns, **_kw):
        def evaluate(_system, _user):
            raise RuntimeError("still down")
        return kmle_grading.Grader(evaluate, backend="gemini")

    monkeypatch.setattr(kmle_grading, "make_grader", failing)
    run_station(cpx, home, expect_page="home")
    history.refresh()
    session_id = history.rows[0]["id"]
    history.select(session_id)
    cpx.messages.clear()
    history.grade_selected()
    assert pump(cpx.root, lambda: not history.grading_ids)
    assert queries.get_session(session_id)["raw_eval_json"] is None
    assert any("still down" in message for _kind, message in cpx.messages)
    assert history.can_grade(session_id)


def test_delete_moves_the_record_to_trash_and_can_be_undone(cpx, home, history):
    run_station(cpx, home)
    session_id = home.result_view.result.session_id
    history.refresh()
    history.select(session_id)

    history.confirm_delete()  # the dialog is declined in tests
    assert cpx.choices == ["기록 삭제"] and len(history.rows) == 1

    history.delete(session_id)
    assert history.rows == [] and kmle_queries.list_sessions() == []
    assert queries.get_session(session_id)["deleted_at"] is not None
    # A trashed CPX row does not surface in the English trash either.
    assert queries.list_trash_sessions() == []

    history.undo_delete()
    assert [row["id"] for row in history.rows] == [session_id]
    assert history.selected_id() == session_id
    assert queries.get_session(session_id)["deleted_at"] is None
