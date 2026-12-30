"""Korean CPX rows in the database: what is stored, and what the English app can see.

Android filters `MainViewModel.sessions` once, before any English screen reads it.
The desktop's single filtering point is `app/db/queries.py`: every English list
and aggregate carries the same clause, and `list_kmle_sessions` is the only
reader of the other side.
"""
from __future__ import annotations

import json

import pytest

from app.analysis import kmle_cpx, kmle_cpx_scorecard, kmle_dev_grader, kmle_session
from app.db import kmle_queries, queries
from app.ui import kmle_grading

TURNS = [
    ("user", "안녕하세요, 학생의사입니다. 어떻게 오셨어요?"),
    ("patient", "소변볼 때 아파서 왔어요."),
    ("user", "배를 눌러 보겠습니다. 아랫배를 촉진하겠습니다."),
    ("patient", ""),
]


@pytest.fixture
def db(tmp_path, monkeypatch):
    import config
    from app.db.database import init_db

    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "store.db"))
    monkeypatch.setattr(config, "DB_BACKUP_DIR", str(tmp_path / "backups"))
    for name in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    init_db()


def _english(mode="encounter", case_id="cardio_001", analysis=None, case=None) -> int:
    session_id = queries.create_session(
        mode=mode, case_name="Chest pain", case_id=case_id, eval_template=mode,
        voice_backend="mock", raw_case_json=case or {"id": case_id}, raw_eval_json=None,
    )
    queries.append_turn(session_id, {"role": "user", "text": "Hello, what brings you in today?"})
    queries.finalize_session(session_id, 120, analysis or {
        "summary_feedback": "ok", "overall_scores": {"grammar": 80.0, "fluency": 70.0},
    })
    queries.save_fluency_metrics(session_id, {"user_word_count": 6, "words_per_minute": 90.0})
    return session_id


def _station(launch=None, *, in_mock=False, dev_mode=True) -> tuple[int, kmle_session.KmleCpxLaunch]:
    """Store one station the way the live session does: draft, stamp, turns, grade."""
    launch = launch or kmle_session.prepare_session("dysuria")
    session_id = queries.create_session(
        mode="kmle_cpx", case_name="draft", case_id=launch.case_id, eval_template=None,
        voice_backend="mock", raw_case_json=json.loads(launch.case_json), raw_eval_json=None,
    )
    kmle_queries.stamp_station_row(session_id, case_name=launch.title, case_id=launch.case_id,
                                   raw_case_json=launch.case_json)
    for role, text in TURNS:
        queries.append_turn(session_id, {"role": role, "text": text})
    stored = kmle_grading.finish_station(session_id, launch.case_json, TURNS, 300,
                                         in_mock=in_mock, dev_mode=dev_mode)
    assert stored.outcome is not None
    return session_id, launch


# ── what a CPX row holds ──────────────────────────────────────────────────────

def test_create_session_files_a_cpx_row_under_its_own_domain(db):
    launch = kmle_session.prepare_session("dysuria")
    by_mode = queries.create_session(
        mode="kmle_cpx", case_name="x", case_id=launch.case_id, eval_template=None,
        voice_backend="mock", raw_case_json={}, raw_eval_json=None,
    )
    # Recognised from the composed case alone, too.
    by_case = queries.create_session(
        mode="encounter", case_name="x", case_id=launch.case_id, eval_template=None,
        voice_backend="mock", raw_case_json=json.loads(launch.case_json), raw_eval_json=None,
    )
    assert queries.get_session(by_mode)["analysis_domain"] == "kmle"
    assert queries.get_session(by_case)["analysis_domain"] == "kmle"
    assert {row["id"] for row in queries.list_kmle_sessions()} == {by_mode, by_case}
    assert queries.list_sessions() == []


def test_finished_station_row_matches_the_android_columns(db):
    session_id, launch = _station()
    row = queries.get_session(session_id)
    assert (row["mode"], row["analysis_domain"], row["eval_template"]) == ("kmle_cpx", "kmle", "kmle_cpx")
    assert row["raw_case_json"] == launch.case_json
    assert row["case_name"] == launch.title and row["case_id"] == launch.case_id
    assert row["end_reason"] == "completed" and row["duration_seconds"] == 300
    # The learner is "doctor"; blank turns are not stored; nothing but role and text.
    assert json.loads(row["raw_transcript"]) == [
        {"role": "doctor", "text": TURNS[0][1]},
        {"role": "patient", "text": TURNS[1][1]},
        {"role": "doctor", "text": TURNS[2][1]},
    ]
    assert row["learner_turn_count"] == 2
    root = kmle_cpx_scorecard.parse_model_json(row["raw_eval_json"])
    assert root["items"] and root["ppi"]
    card = kmle_session.stored_scorecard(row)
    assert card.overall is not None
    assert row["summary_feedback"] == kmle_session.summary_feedback(card)
    assert row["raw_claude_response"] is None


def test_grading_usage_lands_in_the_cost_columns(db, monkeypatch):
    from app.analysis import analysis_providers, cost_tracker

    monkeypatch.setenv("GEMINI_API_KEY", "AIza" + "k" * 35)
    queries.set_setting("feedback_backend", "gemini")
    seen = {}

    def fake(backend, system_prompt, user_prompt, *_a, **_k):
        seen.update(backend=backend, system=system_prompt, user=user_prompt)
        session = kmle_cpx.session_case(kmle_session.prepare_session("dysuria").case_json)
        return kmle_dev_grader.reply(session, TURNS), {
            "input_tokens": 9000, "output_tokens": 1500, "cached_tokens": 0,
            "model_used": "gemini-3.5-flash",
        }

    monkeypatch.setattr(analysis_providers, "evaluate_prompts_with_usage", fake)
    session_id, launch = _station(dev_mode=False)

    session = kmle_cpx.session_case(launch.case_json)
    system, user = kmle_cpx.build_grading_prompts(session, kmle_grading.stored_turns(TURNS))
    assert (seen["backend"], seen["system"], seen["user"]) == ("gemini", system, user)
    row = queries.get_session(session_id)
    assert row["analysis_model"] == "gemini-3.5-flash"
    assert (row["claude_input_tokens"], row["claude_output_tokens"]) == (9000, 1500)
    expected = cost_tracker.compute_analysis_cost("gemini", 9000, 1500, 0, "gemini-3.5-flash")
    assert row["claude_cost_usd"] == pytest.approx(expected) and expected > 0
    assert row["total_cost_usd"] == pytest.approx(expected)
    # Money is money: the cost report reads CPX rows, the English screens do not.
    assert [r["id"] for r in queries.list_sessions(include_kmle=True)] == [session_id]
    assert queries.get_weekly_cost() == pytest.approx(expected)


def test_grader_choice_follows_the_keys_that_exist(db, monkeypatch):
    session = kmle_cpx.session_case(kmle_session.prepare_session("dysuria").case_json)
    # No key anywhere: nothing to grade with, the card is stored locked.
    assert kmle_grading.make_grader(session, TURNS).evaluate is None
    # `--dev` never needs one.
    assert kmle_grading.make_grader(session, TURNS, dev_mode=True).backend == "mock"
    # One Gemini key runs everything, whatever provider the setting names.
    queries.set_setting("feedback_backend", "claude")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza" + "k" * 35)
    grader = kmle_grading.make_grader(session, TURNS)
    assert grader.backend == "gemini" and grader.evaluate is not None
    # The keyless demo setting does not block grading once a key exists.
    queries.set_setting("feedback_backend", "demo")
    assert kmle_grading.make_grader(session, TURNS).backend == "gemini"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-" + "k" * 30)
    queries.set_setting("feedback_backend", "claude")
    assert kmle_grading.make_grader(session, TURNS).backend == "claude"


def test_mock_station_swallows_a_grading_failure_and_a_practice_station_does_not(db, monkeypatch):
    def failing(session, turns, **_kw):
        def evaluate(_system, _user):
            raise RuntimeError("quota")
        return kmle_grading.Grader(evaluate, backend="gemini")

    monkeypatch.setattr(kmle_grading, "make_grader", failing)
    launch = kmle_session.prepare_session("dysuria")
    sid = queries.create_session(
        mode="kmle_cpx", case_name="x", case_id=launch.case_id, eval_template=None,
        voice_backend="mock", raw_case_json={}, raw_eval_json=None,
    )
    stored = kmle_grading.finish_station(sid, launch.case_json, TURNS, 60, in_mock=False)
    assert stored.outcome is None and stored.error == "quota"
    row = queries.get_session(sid)
    assert row["end_reason"] == "analysis_failed" and row["raw_eval_json"] is None
    assert row["raw_case_json"] == launch.case_json and row["learner_turn_count"] == 2

    sid = queries.create_session(
        mode="kmle_cpx", case_name="x", case_id=launch.case_id, eval_template=None,
        voice_backend="mock", raw_case_json={}, raw_eval_json=None,
    )
    stored = kmle_grading.finish_station(sid, launch.case_json, TURNS, 60, in_mock=True)
    assert stored.outcome is not None and not stored.outcome.graded
    row = queries.get_session(sid)
    assert row["end_reason"] == "completed"
    assert row["raw_eval_json"] == kmle_cpx_scorecard.locked_placeholder()


def test_override_is_stored_beside_the_grade_and_refused_for_an_ungraded_row(db):
    session_id, _launch = _station()
    card = kmle_session.stored_scorecard(queries.get_session(session_id))
    missed = next(it for s in card.sections for it in s.items if it.status == kmle_cpx.STATUS_MISSED)
    updated = kmle_grading.apply_override(session_id, missed.key, kmle_cpx.STATUS_DONE)
    assert updated.scorecard.overall >= card.overall
    stored = json.loads(queries.get_session(session_id)["raw_eval_json"])
    assert stored[kmle_cpx_scorecard.OVERRIDES_KEY] == {missed.key: "done"}
    assert kmle_grading.stored_result(session_id).scorecard == updated.scorecard

    kmle_queries.update_raw_eval(session_id, kmle_cpx_scorecard.locked_placeholder())
    assert kmle_grading.apply_override(session_id, missed.key, kmle_cpx.STATUS_DONE) is None
    assert kmle_grading.apply_override(99999, missed.key, kmle_cpx.STATUS_DONE) is None


# ── what the English app sees ─────────────────────────────────────────────────

def test_english_lists_and_aggregates_never_include_a_cpx_row(db):
    cpx_id, launch = _station()
    # Make the CPX row look as "analyzed" as a row can, so only the filter keeps it out.
    from app.db.database import get_connection

    conn = get_connection()
    conn.execute(
        "UPDATE sessions SET raw_claude_response='{}', user_word_count=40, grammar_score=10 WHERE id=?",
        (cpx_id,),
    )
    conn.commit()
    conn.close()

    assert queries.list_sessions() == []
    assert queries.list_sessions_by_mode("kmle_cpx") == []
    assert queries.list_clinical_sessions() == []
    assert queries.get_all_transcripts() == [] and queries.get_all_clinical_transcripts() == []
    assert queries.get_sessions_for_case(launch.case_id) == []
    assert queries.get_total_sessions_analyzed() == 0
    assert queries.get_everyday_sessions_analyzed() == 0
    assert queries.get_lifetime_stats()["sessions"] == 0
    assert queries.get_streak() == 0 and queries.has_session_today() is False
    assert queries.get_days_since_last_session() is None
    assert queries.get_confidence_trend()["this_week"] == {}
    assert queries.get_latest_presentable_session() is None
    assert queries.get_session_recommendation()["total_sessions"] == 0
    assert queries.get_demo_tour_stats([launch.case_id])["sessions"] == 0
    # The clinical-domain builders read `list_clinical_sessions`, already empty above.
    assert queries.get_diagnostic_profile() == queries.get_diagnostic_profile()

    # The same English case played in English is counted; the CPX row still is not.
    english_id = _english(case_id=launch.case_id)
    assert [row["id"] for row in queries.list_sessions()] == [english_id]
    assert [row["id"] for row in queries.get_sessions_for_case(launch.case_id)] == [english_id]
    assert [row["id"] for row in queries.list_clinical_sessions()] == [english_id]
    assert len(queries.get_all_transcripts()) == 1
    assert queries.get_total_sessions_analyzed() == 1
    assert queries.get_lifetime_stats()["sessions"] == 1
    assert queries.get_streak() == 1 and queries.has_session_today() is True
    assert queries.get_confidence_trend()["this_week"]["session_count"] == 1
    assert [row["id"] for row in queries.list_kmle_sessions()] == [cpx_id]


def test_the_list_every_english_screen_reads_is_the_filtered_one(db):
    """History, the dashboard, the review builder and the feedback trends all call `list_sessions()`."""
    cpx_id, _launch = _station()
    english_id = _english()
    from app.analysis import score_domains

    rows = queries.list_sessions(limit=200)
    assert [row["id"] for row in rows] == [english_id]
    assert not any(score_domains.is_kmle_session(row) for row in rows)
    everything = queries.list_sessions(include_kmle=True)
    assert kmle_session.english_sessions(everything) == rows
    assert [r["id"] for r in kmle_session.kmle_sessions(everything)] == [cpx_id]


def test_trashed_cpx_row_stays_out_of_the_english_trash_and_is_purged_with_the_rest(db):
    cpx_id, _launch = _station()
    english_id = _english()
    queries.soft_delete_session(cpx_id)
    queries.soft_delete_session(english_id)
    assert [row["id"] for row in queries.list_trash_sessions()] == [english_id]
    assert queries.list_kmle_sessions() == []
    queries.restore_session(cpx_id)
    assert [row["id"] for row in queries.list_kmle_sessions()] == [cpx_id]
    queries.soft_delete_session(cpx_id)
    assert queries.purge_old_trash(days=-1) == 2
    assert queries.get_session(cpx_id) is None


def test_discarded_and_failed_rows_keep_their_reason(db):
    launch = kmle_session.prepare_session("dysuria")
    sid = queries.create_session(
        mode="kmle_cpx", case_name="x", case_id=launch.case_id, eval_template=None,
        voice_backend="mock", raw_case_json=json.loads(launch.case_json), raw_eval_json=None,
    )
    assert queries.get_session(sid)["end_reason"] == "in_progress"
    kmle_queries.mark_discarded(sid, 12)
    row = queries.get_session(sid)
    assert (row["end_reason"], row["duration_seconds"]) == ("discarded", 12)
    assert not kmle_session.is_record(row)


def test_live_voice_cost_is_estimated_like_any_other_session(db, monkeypatch):
    from app.analysis import analysis_providers

    monkeypatch.setenv("GEMINI_API_KEY", "AIza" + "k" * 35)
    queries.set_setting("feedback_backend", "gemini")
    launch = kmle_session.prepare_session("dysuria")
    session = kmle_cpx.session_case(launch.case_json)
    monkeypatch.setattr(
        analysis_providers, "evaluate_prompts_with_usage",
        lambda *_a, **_k: (kmle_dev_grader.reply(session, TURNS), {
            "input_tokens": 9000, "output_tokens": 1500, "cached_tokens": 0,
            "model_used": "gemini-3.5-flash",
        }),
    )
    session_id = queries.create_session(
        mode="kmle_cpx", case_name="x", case_id=launch.case_id, eval_template=None,
        voice_backend="gemini", raw_case_json=json.loads(launch.case_json), raw_eval_json=None,
    )
    stored = kmle_grading.finish_station(session_id, launch.case_json, TURNS, 600)
    assert stored.outcome is not None and stored.outcome.graded
    row = queries.get_session(session_id)
    assert row["voice_cost_usd"] > 0 and row["claude_cost_usd"] > 0
    assert row["total_cost_usd"] == pytest.approx(row["voice_cost_usd"] + row["claude_cost_usd"], abs=1e-6)
    assert row["cost_estimated"] == 1 and row["cost_report_path"] is None

    # The offline patient costs nothing to talk to, and nothing about that is an estimate.
    offline, _ = _station()
    row = queries.get_session(offline)
    assert (row["voice_cost_usd"], row["total_cost_usd"], row["cost_estimated"]) == (0.0, 0.0, 0)
