import asyncio
import base64
import json
import queue

import pytest

from app.voice.capabilities import capabilities_for, plan_playback_speed
from app.voice.openai_client import OpenAIRealtimeClient


def test_backend_capabilities_match_documented_speed_support():
    openai = capabilities_for("openai")
    gemini = capabilities_for("gemini")
    assert openai.native_speed_min == 0.25
    assert openai.native_speed_max == 1.5
    assert openai.native_speed_turn_boundary_only is True
    assert gemini.has_native_speed is False
    assert gemini.local_speed_buffering == "streaming_jitter_buffer"


@pytest.mark.parametrize(
    ("backend", "requested", "provider", "local", "buffered", "experimental"),
    [
        ("openai", 1.25, 1.25, 1.0, False, False),
        ("openai", 2.25, 1.5, 1.5, False, True),
        ("gemini", 0.75, 1.0, 0.75, False, False),
        ("gemini", 1.0, 1.0, 1.0, False, False),
        ("mock", 2.0, 1.0, 1.0, False, True),
    ],
)
def test_speed_plan_is_explicit_and_composable(
    backend, requested, provider, local, buffered, experimental,
):
    plan = plan_playback_speed(backend, requested)
    assert plan.requested == pytest.approx(requested)
    assert plan.provider_speed == pytest.approx(provider)
    assert plan.local_speed == pytest.approx(local)
    assert plan.buffer_full_turn is buffered
    assert plan.experimental is experimental


def test_openai_session_config_uses_current_nested_schema():
    config = OpenAIRealtimeClient.build_session_config(
        "practice prompt", {"voice_name": "marin", "provider_speed": 9}, "gpt-realtime-2.1"
    )
    assert config["type"] == "realtime"
    assert config["model"] == "gpt-realtime-2.1"
    assert config["output_modalities"] == ["audio"]
    assert config["audio"]["input"]["format"] == {"type": "audio/pcm", "rate": 24000}
    assert config["audio"]["output"]["format"] == {"type": "audio/pcm", "rate": 24000}
    assert config["audio"]["output"]["voice"] == "marin"
    assert config["audio"]["output"]["speed"] == 1.5


def test_websocket_header_keyword_supports_old_and_new_clients():
    def old_connect(uri, extra_headers=None):
        pass

    def new_connect(uri, additional_headers=None):
        pass

    headers = {"Authorization": "Bearer test"}
    assert OpenAIRealtimeClient._websocket_header_kwargs(old_connect, headers) == {
        "extra_headers": headers
    }
    assert OpenAIRealtimeClient._websocket_header_kwargs(new_connect, headers) == {
        "additional_headers": headers
    }


class _FakeWebSocket:
    def __init__(self, events=()):
        self._events = iter(json.dumps(event) for event in events)
        self.sent = []

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._events)
        except StopIteration as exc:
            raise StopAsyncIteration from exc

    async def send(self, payload):
        self.sent.append(json.loads(payload))


def test_openai_speed_update_waits_for_response_done():
    client = OpenAIRealtimeClient(queue.Queue())
    client._running = True
    client._response_active = True
    ws = _FakeWebSocket([
        {"type": "response.output_audio.done"},
    ])
    client._ws = ws

    async def before_boundary():
        await client.request_output_speed(1.4)
        await client._receive_loop()

    asyncio.run(before_boundary())
    assert ws.sent == []
    assert client._pending_output_speed == pytest.approx(1.4)
    assert client._response_active is True

    ws._events = iter([json.dumps({"type": "response.done"})])
    asyncio.run(client._receive_loop())
    assert ws.sent == [{
        "type": "session.update",
        "session": {"type": "realtime", "audio": {"output": {"speed": 1.4}}},
    }]
    assert client._response_active is False
    assert client._pending_output_speed is None


def test_openai_current_audio_and_transcript_events_are_emitted():
    ui_queue = queue.Queue()
    client = OpenAIRealtimeClient(ui_queue)
    client._running = True
    audio = b"\x01\x02\x03\x04"
    client._ws = _FakeWebSocket([
        {"type": "response.created"},
        {"type": "response.output_audio_transcript.delta", "delta": "Gate B "},
        {"type": "response.output_audio_transcript.done", "transcript": "Gate B twelve"},
        {"type": "response.output_audio.delta", "delta": base64.b64encode(audio).decode()},
        {"type": "response.output_audio.done"},
        {"type": "response.done"},
    ])

    asyncio.run(client._receive_loop())
    events = []
    while not ui_queue.empty():
        events.append(ui_queue.get_nowait())
    assert sum(e.get("type") == "audio_turn_started" for e in events) == 1
    assert any(e.get("type") == "transcript" and e.get("text") == "Gate B twelve" for e in events)
    assert any(e.get("type") == "audio_out" and e.get("data") == audio for e in events)
    assert sum(e.get("type") == "audio_turn_done" for e in events) == 1


def test_openai_barge_in_discards_in_flight_audio():
    ui_queue = queue.Queue()
    client = OpenAIRealtimeClient(ui_queue)
    client._running = True
    first = b"first"
    stale = b"stale"
    client._ws = _FakeWebSocket([
        {"type": "response.created"},
        {"type": "response.output_audio.delta", "delta": base64.b64encode(first).decode()},
        {"type": "input_audio_buffer.speech_started"},
        {"type": "response.output_audio.delta", "delta": base64.b64encode(stale).decode()},
        {"type": "response.output_audio_transcript.done", "transcript": "abandoned answer"},
        {"type": "response.output_audio.done"},
        {"type": "response.done"},
    ])

    asyncio.run(client._receive_loop())
    events = []
    while not ui_queue.empty():
        events.append(ui_queue.get_nowait())
    assert [e["data"] for e in events if e.get("type") == "audio_out"] == [first]
    assert sum(e.get("type") == "audio_interrupted" for e in events) == 1
    assert not any(e.get("type") == "audio_turn_done" for e in events)
    assert not any(e.get("type") == "transcript" for e in events)
