"""The offline halves of the Korean CPX track: `--dev` patient, `--dev` grader, live prompt."""
from __future__ import annotations

import queue

from app.analysis import kmle_cpx, kmle_cpx_scorecard, kmle_dev_grader, kmle_session, sp_script
from app.voice import mock_client
from app.voice.factory import create_voice_client


def _launch():
    return kmle_session.prepare_session(
        "dysuria", get_setting=lambda _key, default="": default, set_setting=lambda _key, _value: None,
    )


def test_live_prompt_is_the_patient_prompt_plus_current_korean_android_notes():
    launch = _launch()
    prompt = kmle_session.live_system_prompt(launch.case_json)
    assert prompt == (
        kmle_cpx.build_patient_prompt(launch.case_json)
        + kmle_session.KMLE_SESSION_NOTES
    )
    assert kmle_session.KMLE_SESSION_NOTES.startswith('\n\n[대화 유지]\n')
    assert '학생의 말이나 계획을 추측해서 완성하거나' in kmle_session.KMLE_SESSION_NOTES
    assert '의학적 조언을 하는 사람이 아닙니다' in kmle_session.KMLE_SESSION_NOTES


def test_mock_patient_speaks_the_korean_script_for_a_cpx_session():
    lines = mock_client.pick_script("kmle_cpx", "urology_039", {})
    assert lines == list(kmle_session.MOCK_PATIENT_LINES)
    # An English encounter on the same case id keeps its English demo patient.
    assert mock_client.pick_script("encounter", "urology_039", {}) != lines

    client = create_voice_client(queue.Queue(), dev_mode=True, mode="kmle_cpx", session_case={"id": "x"})
    assert client._lines == list(kmle_session.MOCK_PATIENT_LINES)
    assert client._user_lines == list(kmle_session.MOCK_LEARNER_LINES)


def test_scripted_learner_performs_one_examination_the_case_can_answer():
    launch = _launch()
    session = kmle_cpx.session_case(launch.case_json)
    revealed: list[str] = []
    for line in kmle_session.MOCK_LEARNER_LINES:
        revealed = kmle_session.detect_exam_maneuvers(session, line, revealed)
    assert revealed == ["abdominal_palpation"]
    assert isinstance(kmle_session.latest_exam_finding(session, revealed), sp_script.Finding)


def test_typed_demo_patient_does_not_read_korean_through_an_english_voice(monkeypatch):
    events: queue.Queue = queue.Queue()
    client = mock_client.MockVoiceClient(events, mode="kmle_cpx", interactive=True)
    client._running = True
    spoken = []
    monkeypatch.setattr(mock_client.threading, "Thread",
                        lambda *a, **k: spoken.append(k) or (_ for _ in ()).throw(AssertionError("TTS started")))
    client._emit_next_ai_line()
    event = events.get_nowait()
    assert (event["role"], event["text"]) == ("patient", kmle_session.MOCK_PATIENT_LINES[0])
    assert spoken == []
    # Past the end of the script the nudge is Korean too.
    client._resp_idx = len(client._lines)
    client._emit_next_ai_line()
    assert "진료 종료 및 채점" in events.get_nowait()["text"]


def test_dev_grader_reply_builds_a_full_card_in_the_real_contract():
    launch = _launch()
    session = kmle_cpx.session_case(launch.case_json)
    turns = [("user", "어떻게 오셨어요?"), ("patient", "아파서요."), ("user", "배를 눌러 보겠습니다.")]
    raw = kmle_dev_grader.reply(session, turns)
    root = kmle_cpx_scorecard.parse_model_json(raw)
    expected = [ci.key for section in session.checklist for ci in section.items
                if section.key not in (kmle_cpx.SECTION_PPI, kmle_cpx.SECTION_CONTENT)]
    assert [item["key"] for item in root["items"]] == expected
    assert {p["id"] for p in root["ppi"]} == {item.id for item in kmle_cpx.scored_ppi(session)}
    card = kmle_cpx_scorecard.build_for_session(session, root)
    assert not card.locked and card.overall is not None
    assert all(section.percent is not None for section in card.sections)
    assert all(score.score is not None for score in card.ppi)
    assert kmle_dev_grader.NOTICE in card.summary  # never mistaken for a real assessment
    statuses = {it.status for s in card.sections for it in s.items}
    assert {kmle_cpx.STATUS_DONE, kmle_cpx.STATUS_PARTIAL, kmle_cpx.STATUS_MISSED} <= statuses

    # With no examination spoken, the examination section earns nothing.
    silent = kmle_cpx_scorecard.build_for_session(
        session, kmle_cpx_scorecard.parse_model_json(kmle_dev_grader.reply(session, turns[:2])))
    exam = next(s for s in silent.sections if s.key == kmle_cpx.SECTION_EXAM)
    assert exam.percent == 0
    # A history-only scope asks for no medical-content verdicts.
    scoped = kmle_cpx.session_case(kmle_cpx.with_scope(launch.case_json, kmle_cpx.SCOPE_HISTORY))
    assert "clinical_content" not in kmle_cpx_scorecard.parse_model_json(kmle_dev_grader.reply(scoped, turns))
