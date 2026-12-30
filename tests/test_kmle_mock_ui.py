"""실전 모의고사: the circuit, its withheld cards, and the estimated verdict (`KmleMockExamScreen`)."""
from __future__ import annotations

from app.analysis import kmle_cpx, kmle_cpx_scorecard, kmle_session
from app.db import kmle_queries
from app.ui import kmle_common as kc
from app.ui import kmle_grading
from tests.kmle_ui_support import EXAM_TURN, cpx, home, pump, say  # noqa: F401


def _labels(widget) -> list[str]:
    out = []
    for child in widget.winfo_children():
        if child.winfo_class() == "Label":
            out.append(str(child.cget("text")))
        out.extend(_labels(child))
    return out


def _play_station(cpx, home) -> None:
    """Enter the next room from the circuit screen, say something, and leave."""
    home.mock_view.enter()
    station = home.station
    assert station._running and home.page == "station"
    say(station, "user", "안녕하세요, 학생의사입니다. 어떻게 오셨어요?")
    say(station, "patient", "어제부터 아파요.")
    say(station, "user", EXAM_TURN)
    station._on_stop()
    assert pump(cpx.root, lambda: home.page == "mock" and not station.grading), home.page


def test_circuit_withholds_cards_survives_a_grading_failure_and_gives_a_verdict(cpx, home, monkeypatch):
    # The learner's own practice settings must not leak into exam conditions.
    kmle_session.write_prefs(kmle_session.KmlePrefs(
        scope=kmle_cpx.SCOPE_HISTORY, show_complaint=True, strict_timer=False,
        show_findings=True, show_checklist_hint=True,
    ))
    home.start_mock_exam(3)
    assert pump(cpx.root, lambda: home.mock is not None and home.page == "mock")
    mock = home.mock
    assert len(mock.launches) == 3 and mock.index == 0
    items = {kmle_cpx.session_case(launch.case_json).presentation.kmle_item for launch in mock.launches}
    assert len(items) == 3 and "" not in items  # three different official items
    text = "\n".join(_labels(home.mock_view))
    assert "시험실 1 / 3" in text
    # The room list never names the presentation ahead of the door.
    assert not any(launch.title in text for launch in mock.launches)

    # Room 1: exam conditions, whatever the practice settings say.
    home.mock_view.enter()
    station = home.station
    assert station.is_mock_station
    assert station.prefs.strict_timer and not station.prefs.show_findings
    assert not station.prefs.show_complaint and not station.prefs.show_checklist_hint
    assert station.session_case.scope == kmle_cpx.SCOPE_FULL
    assert station.side_panel_visible()  # the sheet is read inside the room
    say(station, "user", EXAM_TURN)
    assert not station.finding_banner_visible() and station._sheet_button["text"] == "문제"
    # No "leave ungraded" way out of an exam room.
    station.ask_end()
    assert cpx.choices == ["진료를 마칠까요?"] and station._running
    station.apply_clock(720)  # the strict clock ends the room
    assert not station._running and cpx.chimes == [True]
    assert pump(cpx.root, lambda: home.page == "mock" and not station.grading)
    assert home.mock.index == 1 and not home.mock.finished
    assert "시험실 2 / 3" in "\n".join(_labels(home.mock_view))
    assert home.result_view.result is None  # the card waits for the summary

    # Room 2: the grader fails. The circuit must not stall.
    real = kmle_grading.make_grader

    def failing(session, turns, **_kw):
        def evaluate(_system, _user):
            raise RuntimeError("quota exhausted")
        return kmle_grading.Grader(evaluate, backend="gemini")

    monkeypatch.setattr(kmle_grading, "make_grader", failing)
    _play_station(cpx, home)
    monkeypatch.setattr(kmle_grading, "make_grader", real)
    assert home.mock.index == 2 and not cpx.messages

    # Room 3, then the summary.
    _play_station(cpx, home)
    mock = home.mock
    assert mock.finished and len(mock.session_ids) == 3
    view = home.mock_view
    assert view.scores[1] is None and view.scores[0] is not None and view.scores[2] is not None
    expected = kmle_cpx.mock_verdict(view.scores)
    assert view.verdict == expected and expected.max == 300 and expected.stations_needed == 2
    text = "\n".join(_labels(view))
    assert "모의고사 결과" in text
    assert f"{expected.total} / 300점 · 통과 스테이션 {expected.stations_passed} / 3" in text
    assert ("추정 결과: 합격권" if expected.passed else "추정 결과: 불합격권") in text
    assert "채점되지 않은 스테이션은 0점으로 계산했어요" in text
    assert "미채점" in text

    # Stored: three CPX rows; the failed one ungraded but complete and re-gradable.
    rows = {row["id"]: row for row in kmle_queries.list_sessions()}
    assert set(rows) == set(mock.session_ids)
    failed = rows[mock.session_ids[1]]
    assert failed["raw_eval_json"] == kmle_cpx_scorecard.locked_placeholder()
    assert failed["end_reason"] == "completed" and failed["learner_turn_count"] == 2
    assert kmle_cpx.mock_exam_id(failed["raw_case_json"]) == mock.id
    outcome = kmle_grading.regrade(failed, dev_mode=True)
    assert outcome.graded and outcome.scorecard.overall is not None

    # A station's card opens from the summary and comes back to it.
    assert home.open_result(mock.session_ids[0], return_to="mock")
    assert home.page == "result"
    home._close_result()
    assert home.page == "mock"

    home.abandon_mock()
    assert home.mock is None and home.page == "home" and kc.packed(home._pages["home"])


def test_a_running_circuit_owns_the_home_tab_until_it_is_abandoned(cpx, home):
    home.start_mock_exam(3)
    assert pump(cpx.root, lambda: home.mock is not None and home.page == "mock")
    home.show("home")
    assert home.page == "mock"
    home.mock_view.confirm_abandon()  # the dialog is declined in tests
    assert home.mock is not None and cpx.choices == ["모의고사를 중단할까요?"]
    home.abandon_mock()
    home.show("home")
    assert home.page == "home"


def test_a_practice_station_is_not_counted_into_a_circuit(cpx, home):
    home.start_mock_exam(3)
    assert pump(cpx.root, lambda: home.mock is not None)
    stray = kmle_session.prepare_session("dysuria")
    assert not kmle_session.in_mock_circuit(stray.case_json, home.mock)
    after, belonged = kmle_session.record_mock_station(home.mock, stray.case_json, 99)
    assert belonged is False and after.session_ids == ()
