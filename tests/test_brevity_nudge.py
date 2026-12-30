"""Free Talk's brevity guard, wired into the live voice session.

Port of the hook in Android's ``VoiceManager.onTranscript``: a long partner turn
in a live Free Talk session seeds one hidden stage note into the provider's
context — no reply requested, nothing added to the transcript.
"""
from __future__ import annotations

import asyncio
import json
import queue
import threading

import pytest

from app.analysis import free_talk
from app.voice import brevity_nudge
from app.voice.base_client import VoiceClient
from app.voice.mock_client import MockVoiceClient
from app.voice.openai_client import OpenAIRealtimeClient
from app.voice.scene_transition import NARRATOR_ROLE

LONG_TURN = " ".join(["word"] * 20)
SHORT_TURN = "Nice! Which trail?"


class _RecordingClient(VoiceClient):
    """A live-model stand-in that records what was seeded."""

    def __init__(self) -> None:
        super().__init__(queue.Queue())
        self.seeded: list[list[tuple[str, str]]] = []

    async def connect(self, system_prompt, voice_config):  # pragma: no cover - unused
        pass

    async def send_audio_chunk(self, chunk):  # pragma: no cover - unused
        pass

    async def close(self):  # pragma: no cover - unused
        pass

    async def seed_history(self, turns=None) -> bool:
        self.seeded.append(list(turns or []))
        return True


class _FakeSocket:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, raw: str) -> None:
        self.sent.append(json.loads(raw))


@pytest.fixture
def voice_loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()


def _drain(loop: asyncio.AbstractEventLoop) -> None:
    asyncio.run_coroutine_threadsafe(asyncio.sleep(0), loop).result(timeout=5)


def test_a_long_partner_turn_seeds_one_narrator_note(voice_loop):
    guard = free_talk.BrevityGuard()
    client = _RecordingClient()
    note = brevity_nudge.after_partner_turn(guard, client, voice_loop, "assistant", LONG_TURN)
    _drain(voice_loop)
    assert note == free_talk.brevity_note(20)
    assert client.seeded == [[(NARRATOR_ROLE, note)]]
    assert guard.nudges_sent == 1


def test_short_turns_learner_turns_and_narration_seed_nothing(voice_loop):
    guard = free_talk.BrevityGuard()
    client = _RecordingClient()
    assert brevity_nudge.after_partner_turn(guard, client, voice_loop, "assistant", SHORT_TURN) is None
    for role in ("user", "doctor", NARRATOR_ROLE):
        assert brevity_nudge.after_partner_turn(guard, client, voice_loop, role, LONG_TURN) is None
    _drain(voice_loop)
    assert client.seeded == []
    assert guard.nudges_sent == 0


def test_no_guard_means_no_op_for_every_other_session(voice_loop):
    client = _RecordingClient()
    assert brevity_nudge.after_partner_turn(None, client, voice_loop, "assistant", LONG_TURN) is None
    _drain(voice_loop)
    assert client.seeded == []


def test_the_scripted_mock_is_never_nudged_and_keeps_the_budget(voice_loop):
    guard = free_talk.BrevityGuard()
    mock = MockVoiceClient(queue.Queue(), mode="lounge")
    assert not brevity_nudge.uses_live_model(mock)
    assert brevity_nudge.after_partner_turn(guard, mock, voice_loop, "assistant", LONG_TURN) is None
    assert guard.nudges_sent == 0
    assert not brevity_nudge.uses_live_model(None)


def test_a_missing_or_closed_loop_is_tolerated():
    guard = free_talk.BrevityGuard()
    client = _RecordingClient()
    assert brevity_nudge.after_partner_turn(guard, client, None, "assistant", LONG_TURN) is None
    closed = asyncio.new_event_loop()
    closed.close()
    assert brevity_nudge.after_partner_turn(guard, client, closed, "assistant", LONG_TURN) is None
    assert guard.nudges_sent == 0


def test_the_session_cap_stops_the_nudges(voice_loop):
    guard = free_talk.BrevityGuard(max_nudges=2)
    client = _RecordingClient()
    notes = [
        brevity_nudge.after_partner_turn(guard, client, voice_loop, "assistant", LONG_TURN)
        for _ in range(4)
    ]
    _drain(voice_loop)
    assert [note is not None for note in notes] == [True, True, False, False]
    assert len(client.seeded) == 2


def test_base_client_seed_history_is_an_inert_default():
    mock = MockVoiceClient(queue.Queue(), mode="lounge")
    assert asyncio.run(mock.seed_history(turns=[(NARRATOR_ROLE, "note")])) is False


def test_openai_seed_history_creates_items_without_asking_for_a_reply():
    client = OpenAIRealtimeClient(queue.Queue())
    client._running = True
    client._ws = _FakeSocket()
    seeded = asyncio.run(client.seed_history(turns=[
        (NARRATOR_ROLE, "stage note"),
        ("user", "learner line"),
        ("assistant", "partner line"),
        ("assistant", "   "),
    ]))
    assert seeded is True
    frames = client._ws.sent
    assert [frame["type"] for frame in frames] == ["conversation.item.create"] * 3
    assert "response.create" not in [frame["type"] for frame in frames]
    assert [(f["item"]["role"], f["item"]["content"][0]["type"], f["item"]["content"][0]["text"])
            for f in frames] == [
        ("user", "input_text", "stage note"),
        ("user", "input_text", "learner line"),
        ("assistant", "output_text", "partner line"),
    ]


def test_openai_seed_history_is_a_no_op_without_a_live_socket():
    client = OpenAIRealtimeClient(queue.Queue())
    assert asyncio.run(client.seed_history(turns=[(NARRATOR_ROLE, "note")])) is False
    client._running = True
    client._ws = _FakeSocket()
    assert asyncio.run(client.seed_history(turns=[])) is False
    assert client._ws.sent == []


def test_session_base_runs_the_guard_on_partner_turns_only(monkeypatch):
    """The one piece of wiring in session_base: every final partner transcript
    turn is offered to the guard; learner turns never are."""
    from app.ui import session_base

    calls: list[tuple] = []
    monkeypatch.setattr(
        brevity_nudge, "after_partner_turn",
        lambda guard, client, loop, role, text: calls.append((guard, client, loop, role, text)),
    )
    monkeypatch.setattr(session_base.queries, "append_turn", lambda *a, **k: None)

    tab = session_base.SessionBase.__new__(session_base.SessionBase)
    tab._transcript = []
    tab._session_id = None
    tab._turn_audio_buffer = bytearray()
    tab._brevity_guard = "GUARD"
    tab._voice_client = "CLIENT"
    tab._voice_loop = "LOOP"
    for name in ("_acknowledge_turn_response", "_append_transcript_turn",
                 "_detect_investigation_orders", "_update_phase_tracking_from_user_turn",
                 "_update_phase_tracking_from_patient_turn", "_on_user_turn", "_on_patient_turn"):
        monkeypatch.setattr(tab, name, lambda *a, **k: None, raising=False)
    monkeypatch.setattr(tab, "_should_display_transcript_turn", lambda *a, **k: False, raising=False)

    tab._handle_event({"type": "transcript", "role": "user", "text": "I went hiking."})
    tab._handle_event({"type": "transcript", "role": "assistant", "text": LONG_TURN})
    assert calls == [("GUARD", "CLIENT", "LOOP", "assistant", LONG_TURN)]
    assert len(tab._transcript) == 2, "the nudge never touches the transcript"
