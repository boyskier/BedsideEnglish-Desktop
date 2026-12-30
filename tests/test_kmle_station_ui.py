"""The Korean CPX station, end to end: problem sheet → turns → finish → stored row → card.

Android: `KmleCpxScreens.kt` (`DoorNoteDialog`, `KmleStationSheet`), the CPX
branches of `MainActivity.kt`'s session screen, and
`MainViewModel.completeKmleCpxSession`.
"""
from __future__ import annotations

import json

from app.analysis import kmle_cpx, kmle_cpx_scorecard, kmle_session
from app.db import kmle_queries, queries
from app.ui import kmle_common as kc
from app.ui import kmle_grading
from tests.kmle_ui_support import EXAM_TURN, STATION, cpx, home, pump, run_station, say  # noqa: F401


def _only_row():
    rows = kmle_queries.list_sessions()
    assert len(rows) == 1
    return rows[0]


# ── the problem sheet ─────────────────────────────────────────────────────────

def test_problem_sheet_rescopes_the_launch_and_remembers_the_practice_settings(cpx, home):
    presentation = next(p for p in home.presentations if p.id == STATION)
    home.open_presentation(presentation)
    assert pump(cpx.root, lambda: home.sheet_dialog is not None)
    dialog = home.sheet_dialog
    assert dialog.launch.scope == kmle_cpx.SCOPE_FULL
    assert kmle_cpx.session_case(dialog.launch.case_json).presentation.id == STATION

    dialog.set_scope(kmle_cpx.SCOPE_HISTORY)
    assert dialog.launch.scope == kmle_cpx.SCOPE_HISTORY
    assert kmle_cpx.session_case(dialog.launch.case_json).scope == kmle_cpx.SCOPE_HISTORY
    # Fewer task lines on the sheet once the scope is history alone.
    assert len(dialog.launch.situation_card.tasks) == 1
    dialog.set_prefs(show_complaint=True, strict_timer=True)

    stored = kmle_session.read_prefs()
    assert stored.scope == kmle_cpx.SCOPE_HISTORY
    assert stored.show_complaint is True and stored.strict_timer is True
    dialog.close()


# ── a whole station ───────────────────────────────────────────────────────────

def test_station_runs_from_sheet_to_stored_row_to_result_card(cpx, home):
    presentation = next(p for p in home.presentations if p.id == STATION)
    home.open_presentation(presentation)
    assert pump(cpx.root, lambda: home.sheet_dialog is not None)
    launch = home.sheet_dialog.launch
    home.sheet_dialog.start()

    station = home.station
    assert station._running and home.page == "station"
    assert kc.packed(home._pages["station"]) and not kc.packed(home._pages["home"])
    # The sheet stays on the desk beside the conversation.
    assert station.side_panel_visible()
    # The draft row is a CPX row from the first moment, so a crash leaves something gradable.
    draft = queries.get_session(station._session_id)
    assert draft["mode"] == "kmle_cpx" and draft["analysis_domain"] == "kmle"
    assert draft["raw_case_json"] == launch.case_json
    assert draft["case_name"] == launch.title

    say(station, "user", "안녕하세요, 학생의사입니다. 어떻게 오셨어요?")
    say(station, "patient", "소변볼 때 아파서 왔어요.")
    assert station.revealed == [] and not station.finding_banner_visible()
    say(station, "user", EXAM_TURN)
    assert station.revealed == ["abdominal_palpation"]
    assert station.finding_banner_visible()
    assert station._sheet_button["text"] == "문제·소견 1"
    shown = station._transcript_text.get("1.0", "end")
    assert "학생의사 (나)" in shown and "환자" in shown and "USER" not in shown

    station._on_stop()
    assert pump(cpx.root, lambda: home.page == "result" and not station.grading)

    row = _only_row()
    assert row["mode"] == "kmle_cpx"
    assert row["analysis_domain"] == "kmle"
    assert row["eval_template"] == "kmle_cpx"
    assert row["raw_case_json"] == launch.case_json
    assert row["end_reason"] == "completed"
    assert row["learner_turn_count"] == 2
    assert row["summary_feedback"].strip()
    turns = json.loads(row["raw_transcript"])
    assert turns == [
        {"role": "doctor", "text": "안녕하세요, 학생의사입니다. 어떻게 오셨어요?"},
        {"role": "patient", "text": "소변볼 때 아파서 왔어요."},
        {"role": "doctor", "text": EXAM_TURN},
    ]
    assert kmle_cpx_scorecard.parse_model_json(row["raw_eval_json"])["items"]
    # None of the English analysis columns were written.
    for column in ("raw_claude_response", "corrections", "anki_cards", "soap_note",
                   "grammar_score", "fluency_score", "checklist_results", "user_word_count"):
        assert row[column] is None, column

    # The card on screen is the card History rebuilds from the stored row.
    shown_result = home.result_view.result
    reopened = kmle_session.open_result(queries.get_session(row["id"]))
    assert shown_result.scorecard == reopened.scorecard
    assert shown_result.scorecard.overall is not None and not shown_result.scorecard.locked
    assert home.result_view.overall_label["text"] == str(reopened.scorecard.overall)
    assert [r.performed for r in shown_result.exam_review if r.maneuver == "abdominal_palpation"] == [True]
    assert home.result_view.status_chips


def test_live_prompt_and_voice_language_are_the_korean_patients(cpx, home):
    launch = kmle_session.prepare_session(STATION)
    assert home.start_station(launch)
    station = home.station
    prompt = station._active_prompt_snapshot
    assert prompt.startswith(kmle_cpx.build_patient_prompt(launch.case_json))
    assert kmle_session.KMLE_SESSION_NOTES in prompt
    assert kmle_session.SESSION_CONTINUITY_NOTE not in prompt
    assert station._extra_voice_config() == {"transcription_language": "ko",'speech_language':'ko-KR'}
    # `--dev` plays the Korean scripted patient, not an English demo case.
    assert station._voice_client._lines == list(kmle_session.MOCK_PATIENT_LINES)
    assert station._voice_client._user_lines == list(kmle_session.MOCK_LEARNER_LINES)


def test_english_machinery_does_not_run_for_a_station(cpx, home, monkeypatch):
    from app.ui import session_base

    def forbidden(*_a, **_k):
        raise AssertionError("the English analysis pipeline ran for a CPX station")

    monkeypatch.setattr(session_base.SessionBase, "_do_analysis", forbidden)
    monkeypatch.setattr(session_base.SessionBase, "_run_analysis", forbidden)
    monkeypatch.setattr(session_base.SessionBase, "_open_feedback", forbidden)
    monkeypatch.setattr(session_base.SessionBase, "_show_self_assessment_dialog", forbidden)
    queries.set_setting("pronunciation_analysis_enabled", "true")

    launch = kmle_session.prepare_session(STATION)
    assert home.start_station(launch)
    station = home.station
    assert station._pron_capture_enabled is False
    # A learner turn with captured audio leaves no keepsake clip and no spool.
    station._turn_audio_buffer.extend(b"\x01\x02" * 4000)
    say(station, "user", EXAM_TURN)
    assert station._pron_turn_files == {} and len(station._turn_audio_buffer) == 0
    assert "learner_audio_path" not in station._transcript[-1]
    station._on_stop()
    assert pump(cpx.root, lambda: home.page == "result" and not station.grading)

    conn = __import__("app.db.database", fromlist=["get_connection"]).get_connection()
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM error_items").fetchone()["n"] == 0
        assert conn.execute("SELECT COUNT(*) AS n FROM debrief_commitments").fetchone()["n"] == 0
    finally:
        conn.close()


def test_first_session_tip_is_left_for_the_english_app(cpx, home):
    from app.ui import coach

    assert not coach.seen(coach.KEY_SESSION_TIP)
    assert home.start_station(kmle_session.prepare_session(STATION))
    assert not coach.seen(coach.KEY_SESSION_TIP)
    shown = home.station._transcript_text.get("1.0", "end")
    assert "Tip:" not in shown and "개발 모드" in shown


# ── the station clock ─────────────────────────────────────────────────────────

def test_clock_announces_two_minutes_and_time_up_without_ending_a_practice_station(cpx, home):
    assert home.start_station(kmle_session.prepare_session(STATION))
    station = home.station
    assert station._station_seconds == 720

    station.apply_clock(599)
    assert station.announcement == "" and cpx.chimes == []
    station.apply_clock(600)
    assert station.announcement == kmle_session.ANNOUNCE_TWO_MINUTES
    assert kc.packed(station._announce_frame)
    assert "종료 2분 전" in station._clock_label["text"]
    assert cpx.chimes == [False]
    station.apply_clock(601)
    assert cpx.chimes == [False]  # announced once

    station.apply_clock(720)
    assert station.announcement == kmle_session.ANNOUNCE_TIME_UP
    assert "시험 종료" in station._clock_label["text"]
    assert cpx.chimes == [False, True]
    assert station._running  # the practice clock only announces


def test_strict_timer_ends_the_station_and_starts_grading(cpx, home):
    kmle_session.write_prefs(kmle_session.KmlePrefs(strict_timer=True))
    assert home.start_station(kmle_session.prepare_session(STATION))
    station = home.station
    say(station, "user", "어떻게 오셨어요?")
    station.apply_clock(720)
    assert not station._running
    assert cpx.chimes == [True]
    assert pump(cpx.root, lambda: home.page == "result" and not station.grading)
    assert _only_row()["end_reason"] == "completed"


def test_practice_switches_decide_what_the_side_panel_shows(cpx, home):
    kmle_session.write_prefs(kmle_session.KmlePrefs(show_findings=False, show_checklist_hint=True))
    assert home.start_station(kmle_session.prepare_session(STATION))
    station = home.station
    say(station, "user", EXAM_TURN)
    assert station.revealed == ["abdominal_palpation"]  # still tracked for the result card
    assert not station.finding_banner_visible()
    assert station._sheet_button["text"] == "문제"

    def panel_text(widget):
        out = []
        for child in widget.winfo_children():
            if child.winfo_class() == "Label":
                out.append(str(child.cget("text")))
            out.extend(panel_text(child))
        return out

    text = "\n".join(panel_text(station._side_scroll.scrollable_frame))
    assert "체크리스트 힌트 (초보용)" in text
    assert "진찰 소견 (학습용)" not in text


# ── leaving without a grade ───────────────────────────────────────────────────

def test_discarded_station_is_not_a_record(cpx, home):
    assert home.start_station(kmle_session.prepare_session(STATION))
    station = home.station
    say(station, "user", "어떻게 오셨어요?")
    station._on_stop(discard=True)
    assert pump(cpx.root, lambda: home.page == "result")
    assert home.result_view.result.scorecard.locked
    assert home.result_view.result.scorecard.answer_key is not None
    assert home.result_view.grade_button is None
    row = _only_row()
    assert row["end_reason"] == "discarded" and row["raw_eval_json"] is None
    # Something was said, so the transcript is still there to grade later.
    assert row["learner_turn_count"] == 1


def test_station_with_nothing_said_is_dropped_from_the_record(cpx, home):
    assert home.start_station(kmle_session.prepare_session(STATION))
    home.station._on_stop()
    assert pump(cpx.root, lambda: home.page == "home")
    row = _only_row()
    assert not kmle_session.is_record(row)
    assert home.sessions == []
    assert any("말한 내용이 없어" in message for _kind, message in cpx.messages)


# ── grading failure ───────────────────────────────────────────────────────────

def test_failed_grade_marks_the_row_and_can_be_graded_again(cpx, home, monkeypatch):
    def failing(session, turns, **_kw):
        def evaluate(_system, _user):
            raise RuntimeError("provider is down")
        return kmle_grading.Grader(evaluate, backend="gemini")

    real = kmle_grading.make_grader
    monkeypatch.setattr(kmle_grading, "make_grader", failing)
    run_station(cpx, home, expect_page="home")

    row = _only_row()
    assert row["end_reason"] == "analysis_failed"
    assert row["raw_eval_json"] is None
    assert json.loads(row["raw_transcript"])[0]["role"] == "doctor"
    assert kmle_session.is_record(row) and kmle_session.stored_overall(row) is None
    assert any("채점하지 못했어요" in message and "provider is down" in message
               for _kind, message in cpx.messages)

    monkeypatch.setattr(kmle_grading, "make_grader", real)
    outcome = kmle_grading.regrade(row, dev_mode=True)
    assert outcome.graded
    regraded = queries.get_session(row["id"])
    assert regraded["end_reason"] == "completed"
    assert kmle_session.stored_overall(regraded) == outcome.scorecard.overall


def test_no_analysis_key_stores_a_locked_card(cpx, home, monkeypatch):
    monkeypatch.setattr(kmle_grading, "make_grader", lambda *_a, **_k: kmle_grading.Grader(None))
    run_station(cpx, home)
    row = _only_row()
    assert row["end_reason"] == "completed"
    assert row["raw_eval_json"] == kmle_cpx_scorecard.locked_placeholder()
    assert row["summary_feedback"] == "채점되지 않음 (분석용 API 키 필요)"
    result = home.result_view.result
    assert result.scorecard.locked and not result.analyzed
    # A locked card offers grading, not disputing.
    assert home.result_view.grade_button is not None


# ── without a key: the typed demo patient ─────────────────────────────────────

def test_keyless_station_is_typed_against_the_scripted_korean_patient(cpx, monkeypatch):
    from app.ui import demo_intro_dialog
    from app.ui.kmle_home_tab import KmleHomeTab

    for name in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    queries.set_setting("voice_backend", "demo")
    queries.set_setting("feedback_backend", "demo")

    def no_english_picker(*_a, **_k):
        raise AssertionError("the English demo case picker opened for a CPX station")

    monkeypatch.setattr(demo_intro_dialog, "show_demo_intro_dialog", no_english_picker)

    tab = KmleHomeTab(cpx.notebook, dev_mode=False)
    launch = kmle_session.prepare_session(STATION)
    assert tab.start_station(launch)
    station = tab.station
    try:
        assert station._typed_demo and kc.packed(station._demo_input_frame)
        assert not kc.packed(station._turn_end_btn)  # nothing to "send" without a microphone
        # The patient greets first, in Korean.
        assert pump(cpx.root, lambda: len(station._transcript) >= 1)
        assert station._transcript[0]["text"] == kmle_session.MOCK_PATIENT_LINES[0]
        assert "체험 환자" in station._transcript_text.get("1.0", "end")

        station._demo_input_var.set(EXAM_TURN)
        station._on_demo_submit()
        assert pump(cpx.root, lambda: len(station._transcript) >= 3)
        assert station._transcript[1] | {"ts": 0} == {
            "turn_index": 1, "role": "user", "text": EXAM_TURN, "ts": 0,
        }
        assert station._transcript[2]["text"] == kmle_session.MOCK_PATIENT_LINES[1]
        assert station.revealed == ["abdominal_palpation"] and station.finding_banner_visible()
    finally:
        station._on_stop()
    assert pump(cpx.root, lambda: tab.page == "result" and not station.grading)

    row = _only_row()
    assert row["voice_backend"] == "demo" and row["end_reason"] == "completed"
    # No key: stored, shown as a locked card, gradable later.
    assert row["raw_eval_json"] == kmle_cpx_scorecard.locked_placeholder()
    assert tab.result_view.result.scorecard.locked
    assert queries.get_demo_tour_stats([launch.case_id])["sessions"] == 0
    assert queries.get_setting("demo_case_id", "") == ""  # the English demo tour was not touched
