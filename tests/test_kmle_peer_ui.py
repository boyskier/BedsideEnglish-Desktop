"""친구와 역할극: role card, recording, transcription, grading, storage (`KmlePeerScreen`).

The recorder and the Gemini call are faked — no microphone, no network.
"""
from __future__ import annotations

import json
import wave
import io

import pytest

from app.analysis import kmle_cpx, kmle_peer, kmle_session
from app.analysis import org_json as oj
from app.db import kmle_queries, queries
from app.ui import kmle_grading
from app.voice import peer_recorder
from tests.kmle_ui_support import STATION, cpx, pump  # noqa: F401

TRANSCRIPT = oj.to_json({"turns": [
    {"speaker": "doctor", "text": "안녕하세요, 학생의사입니다. 어떻게 오셨어요?"},
    {"speaker": "patient", "text": "소변볼 때 아파서 왔어요."},
    {"speaker": "other", "text": "잠깐만, 다시 할게."},
    {"speaker": "doctor", "text": "배를 눌러 보겠습니다."},
    {"speaker": "patient", "text": "네."},
]})


class FakeRecorder:
    def __init__(self, audio=(b"RIFFfake", "audio/wav")):
        self.audio = audio
        self.started = 0
        self.limit_reached = False

    def start(self, device_label: str = "") -> None:
        self.started += 1

    def stop(self):
        return self.audio

    def stop_quietly(self) -> None:
        pass


@pytest.fixture
def peer(cpx):
    """A home tab whose peer screen records with `FakeRecorder` (not `--dev`: the real path)."""
    from app.ui.kmle_home_tab import KmleHomeTab

    recorder = FakeRecorder()
    tab = KmleHomeTab(cpx.notebook, dev_mode=False, peer_recorder=recorder)
    cpx.notebook.add(tab.frame, text="스테이션")
    tab.recorder = recorder
    return tab


def _labels(widget) -> list[str]:
    out = []
    for child in widget.winfo_children():
        if child.winfo_class() == "Label":
            out.append(str(child.cget("text")))
        out.extend(_labels(child))
    return out


def test_role_card_is_on_its_own_tab_and_comes_from_the_script(cpx, peer):
    launch = kmle_session.prepare_session(STATION)
    peer.open_peer(launch)
    view = peer.peer_view
    assert peer.page == "peer" and kmle_peer.is_peer(view.launch.case_json)
    card = kmle_peer.role_card(view.session_case)

    doctor_side = _labels(view)
    assert view.session_case.situation_card.intro in doctor_side
    assert card.who not in doctor_side  # the doctor's tab never shows the role card

    view.select_tab(1)
    patient_side = _labels(view)
    assert card.who in patient_side and card.speaker_note in patient_side
    assert "학생의사 역할은 이 화면을 보지 마세요. 환자 역할을 맡은 친구만 읽습니다." in patient_side
    assert f"• {card.rules[0]}" in patient_side
    assert card.facts and card.facts[0].topic in patient_side and card.facts[0].answer in patient_side
    name, painful = card.exam_reactions[0]
    assert any(line.startswith(f"• {name}: ") for line in patient_side)


def test_recording_is_transcribed_graded_and_stored_as_a_peer_session(cpx, peer, monkeypatch):
    calls = {}

    def fake_transcribe(api_key, model, audio, mime_type, prompt, response_schema=None):
        calls.update(api_key=api_key, model=model, audio=audio, mime_type=mime_type,
                     prompt=prompt, schema=response_schema)
        return TRANSCRIPT

    def fake_evaluate(backend, system_prompt, user_prompt, *_a, **_k):
        calls["grader_backend"] = backend
        calls["grader_user_prompt"] = user_prompt
        session = kmle_cpx.session_case(peer.peer_view.launch.case_json)
        turns = kmle_peer.parse_transcript(TRANSCRIPT)
        from app.analysis import kmle_dev_grader

        return kmle_dev_grader.reply(session, turns), {
            "input_tokens": 1200, "output_tokens": 300, "cached_tokens": 0,
            "model_used": "gemini-3.5-flash",
        }

    from app.analysis import analysis_providers
    from app.api import gemini_service

    monkeypatch.setenv("GEMINI_API_KEY", "AIza" + "k" * 35)
    monkeypatch.setattr(gemini_service, "transcribe_long_recording", fake_transcribe)
    monkeypatch.setattr(analysis_providers, "evaluate_prompts_with_usage", fake_evaluate)
    queries.set_setting("feedback_backend", "gemini")

    launch = kmle_session.prepare_session(STATION)
    peer.open_peer(launch)
    view = peer.peer_view
    view.start_recording()
    assert view.recording and peer.recorder.started == 1
    assert str(view._back_button["state"]) == "disabled"  # no leaving mid-recording
    view.close()
    assert peer.page == "peer"
    view.apply_clock(600)
    view.apply_clock(720)
    assert cpx.chimes == [False, True]
    assert "시험 종료" in view._status_label["text"]

    view.stop_and_grade()
    assert not view.recording and view.stage == "transcribing"
    assert pump(cpx.root, lambda: peer.page == "result")

    # The transcription call: the real recording, its real MIME type, long-form prompt + schema.
    assert calls["audio"] == b"RIFFfake" and calls["mime_type"] == "audio/wav"
    assert calls["prompt"] == kmle_peer.transcription_prompt(view.session_case)
    assert calls["schema"] == kmle_peer.transcription_schema()
    assert calls["api_key"].startswith("AIza")
    # The same grader as an AI-patient station, fed the labelled transcript.
    assert calls["grader_backend"] == "gemini"
    assert "배를 눌러 보겠습니다." in calls["grader_user_prompt"]
    assert "잠깐만, 다시 할게." not in calls["grader_user_prompt"]  # off-script chatter dropped

    rows = kmle_queries.list_sessions()
    assert len(rows) == 1
    row = rows[0]
    assert row["mode"] == "kmle_cpx" and row["analysis_domain"] == "kmle"
    assert row["eval_template"] == "kmle_cpx" and row["voice_backend"] == "peer"
    assert row["end_reason"] == "completed" and row["duration_seconds"] == 720
    assert kmle_peer.is_peer(row["raw_case_json"])
    assert row["case_name"] == launch.title and row["case_id"] == launch.case_id
    assert json.loads(row["raw_transcript"]) == [
        {"role": "doctor", "text": "안녕하세요, 학생의사입니다. 어떻게 오셨어요?"},
        {"role": "patient", "text": "소변볼 때 아파서 왔어요."},
        {"role": "doctor", "text": "배를 눌러 보겠습니다."},
        {"role": "patient", "text": "네."},
    ]
    assert row["learner_turn_count"] == 2 and row["summary_feedback"].strip()
    assert row["analysis_model"] == "gemini-3.5-flash"
    assert row["claude_input_tokens"] == 1200 and row["claude_output_tokens"] == 300
    assert row["total_cost_usd"] is not None and row["total_cost_usd"] > 0
    # English screens never see it.
    assert queries.list_sessions() == []

    result = peer.result_view.result
    assert result.session_id == row["id"] and not result.scorecard.locked
    assert [r.performed for r in result.exam_review if r.maneuver == "abdominal_palpation"] == [True]
    assert view.recorded is None  # the recording has done its job


def test_no_doctor_speech_is_reported_and_nothing_is_stored_then_retry_grades(cpx, peer, monkeypatch):
    from app.analysis import analysis_providers
    from app.api import gemini_service

    replies = [oj.to_json({"turns": [{"speaker": "patient", "text": "아파요."}]}), TRANSCRIPT]
    monkeypatch.setenv("GEMINI_API_KEY", "AIza" + "k" * 35)
    monkeypatch.setattr(gemini_service, "transcribe_long_recording",
                        lambda **_k: replies.pop(0))

    def fake_evaluate(backend, system_prompt, user_prompt, *_a, **_k):
        from app.analysis import kmle_dev_grader

        session = kmle_cpx.session_case(peer.peer_view.launch.case_json)
        return kmle_dev_grader.reply(session, kmle_peer.parse_transcript(TRANSCRIPT)), {}

    monkeypatch.setattr(analysis_providers, "evaluate_prompts_with_usage", fake_evaluate)

    peer.open_peer(kmle_session.prepare_session(STATION))
    view = peer.peer_view
    view.start_recording()
    view.stop_and_grade()
    assert pump(cpx.root, lambda: view.stage is None)
    assert "녹음에서 학생의사의 말을 찾지 못했어요" in view.error
    assert view._error_label["text"] == view.error
    assert kmle_queries.list_sessions() == [] and peer.page == "peer"
    assert view.recorded is not None  # kept, so 다시 채점 needs no second recording

    view.grade()
    assert pump(cpx.root, lambda: peer.page == "result")
    assert len(kmle_queries.list_sessions()) == 1


def test_transcription_needs_a_gemini_key(cpx, peer, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    peer.open_peer(kmle_session.prepare_session(STATION))
    view = peer.peer_view
    view.start_recording()
    view.stop_and_grade()
    assert pump(cpx.root, lambda: view.stage is None)
    assert "Gemini API 키가 필요해요" in view.error
    assert kmle_queries.list_sessions() == []


def test_empty_recording_and_microphone_failure_are_reported(cpx, peer):
    peer.open_peer(kmle_session.prepare_session(STATION))
    view = peer.peer_view
    peer.recorder.audio = None
    view.start_recording()
    view.stop_and_grade()
    assert view.stage is None and "녹음된 소리가 없어요" in view.error

    def broken(_label=""):
        raise RuntimeError("no input device")

    peer.recorder.start = broken
    view.start_recording()
    assert not view.recording and "녹음을 시작하지 못했어요: no input device" == view.error


def test_dev_mode_peer_flow_needs_no_microphone_or_key(cpx, monkeypatch):
    from app.ui.kmle_home_tab import KmleHomeTab

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    tab = KmleHomeTab(cpx.notebook, dev_mode=True)
    tab.open_peer(kmle_session.prepare_session(STATION))
    view = tab.peer_view
    view.start_recording()
    view.stop_and_grade()
    assert pump(cpx.root, lambda: tab.page == "result")
    row = kmle_queries.list_sessions()[0]
    assert row["voice_backend"] == "peer"
    assert json.loads(row["raw_transcript"])[0]["text"] == kmle_session.MOCK_LEARNER_LINES[0]


# ── the recorder ───────────────────────────────────────────────────────────────

def _wav_info(data: bytes):
    with wave.open(io.BytesIO(data), "rb") as handle:
        return handle.getframerate(), handle.getnchannels(), handle.getsampwidth(), handle.getnframes()


def test_recording_is_wav_at_the_highest_rate_that_fits_inline():
    one_minute = bytes(peer_recorder.CAPTURE_RATE * 2 * 60)
    data, mime = peer_recorder.encode(one_minute)
    assert mime == "audio/wav" == peer_recorder.MIME_TYPE
    assert _wav_info(data) == (16_000, 1, 2, 16_000 * 60)

    twelve_minutes = bytes(peer_recorder.CAPTURE_RATE * 2 * 60 * 12)
    data, mime = peer_recorder.encode(twelve_minutes)
    rate, channels, width, frames = _wav_info(data)
    assert (rate, channels, width) == (8_000, 1, 2)
    assert frames == 8_000 * 60 * 12
    assert len(data) <= peer_recorder.MAX_INLINE_BYTES + 44
    # A whole station fits; so does the longest recording the recorder will take.
    assert peer_recorder.MAX_SECONDS > 12 * 60


def test_recorder_captures_chunks_and_stops_at_its_size_limit(monkeypatch):
    class FakeCapture:
        def __init__(self, on_chunk, sample_rate, device=None):
            self.on_chunk = on_chunk
            self.sample_rate = sample_rate
            self.stopped = False

        def start(self):
            pass

        def stop(self):
            self.stopped = True

    monkeypatch.setattr(peer_recorder, "AudioCapture", FakeCapture)
    monkeypatch.setattr(peer_recorder, "sounddevice_available", lambda: True)
    monkeypatch.setattr(peer_recorder, "resolve_input_device", lambda label: None)
    hits = []
    recorder = peer_recorder.PeerRecorder(on_limit=lambda: hits.append(True))
    assert recorder.stop() is None  # never started

    recorder.start()
    capture = recorder._capture
    assert capture.sample_rate == 16_000 and recorder.is_recording
    capture.on_chunk(b"\x10\x00" * 1600)
    assert recorder.stop() is None and capture.stopped  # a tenth of a second is not a recording

    recorder.start()
    capture = recorder._capture
    for _ in range(30):
        capture.on_chunk(b"\x10\x27" * 1600)
    assert recorder.level > 0
    data, mime = recorder.stop()
    assert mime == "audio/wav" and _wav_info(data)[3] == 1600 * 30

    recorder.start()
    recorder._limit_bytes = 6400
    capture = recorder._capture
    for _ in range(5):
        capture.on_chunk(b"\x10\x27" * 1600)
    assert recorder.limit_reached and hits == [True]
    with recorder._lock:
        assert len(recorder._buffer) == 6400
    recorder.stop_quietly()
    assert not recorder.is_recording
