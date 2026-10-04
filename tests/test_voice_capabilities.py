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


# ── LOG-29b ──────────────────────────────────────────────────────────────────
# What the golden vectors cannot reach. JSON carries no non-finite number, so
# ±Infinity has no vector; and "is there exactly one meter function" is a fact
# about the module graph, not about any one call's output.

def test_infinity_clamps_instead_of_taking_the_nan_exit():
    """The NaN guard must be narrow.

    A guard written as "not finite" would send ±Infinity to the neutral 1.0 and
    silently discard a slider dragged to either end.
    """
    fastest = plan_playback_speed("gemini", float("inf"))
    slowest = plan_playback_speed("gemini", float("-inf"))
    assert fastest.requested == pytest.approx(2.5)
    assert fastest.local_speed == pytest.approx(2.5)
    assert slowest.requested == pytest.approx(0.5)
    assert slowest.local_speed == pytest.approx(0.5)
    assert "NaN" not in fastest.explanation
    assert "NaN" not in slowest.explanation


def test_nan_returns_neutral_not_the_slowest_speed():
    """`max(0.5, nan)` is 0.5 in Python — the bug this guard exists to prevent.

    Kotlin needs no such guard because its clamp is written the other way round;
    the shared answer is the neutral speed, not the slow end of the slider.
    """
    plan = plan_playback_speed("gemini", float("nan"))
    assert plan.requested == pytest.approx(1.0)
    assert plan.local_speed == pytest.approx(1.0)
    assert plan.explanation == "Default speed due to NaN input"


def test_non_numeric_speed_falls_back_to_neutral():
    """Desktop-local: these callers read a Tk variable, which can yield a string."""
    assert plan_playback_speed("gemini", "fast").requested == pytest.approx(1.0)
    assert plan_playback_speed("gemini", None).requested == pytest.approx(1.0)


def test_demo_and_mock_are_planned_differently():
    """Both run MockVoiceClient; only `demo` asks for a local speed.

    Dropping the `demo` branch does not raise — the slider just stops moving in
    the keyless demo the first-run learner is standing in.
    """
    demo = plan_playback_speed("demo", 0.75)
    mock = plan_playback_speed("mock", 0.75)
    assert demo.local_speed == pytest.approx(0.75)
    assert mock.local_speed == pytest.approx(1.0)
    assert demo.explanation != mock.explanation


def test_registry_keys_match_the_backend_they_declare():
    """A key/field mismatch makes a backend unreachable without any error."""
    from app.voice.capabilities import BACKEND_CAPABILITIES

    for key, caps in BACKEND_CAPABILITIES.items():
        assert caps.backend == key


def test_there_is_exactly_one_mic_meter():
    """One calibration, two meters (ledger LOG-29b).

    The live-session meter (LOG-29g) and the push-to-talk recorder must answer
    "is the app hearing me right now?" identically. A second copy would not
    fail — it would read plausibly and disagree, and only one of the two would
    be wrong about a dead microphone.
    """
    from app.voice import attempt_recorder, mic_level

    assert attempt_recorder.pcm16_mic_level is mic_level.pcm16_mic_level
    assert attempt_recorder.MIC_LEVEL_FULL_SCALE is mic_level.MIC_LEVEL_FULL_SCALE


def test_mic_level_rises_with_amplitude_and_pins_at_full_scale():
    """A property no single frozen vector states."""
    from app.voice.mic_level import MIC_LEVEL_FULL_SCALE, pcm16_mic_level

    def tone(amplitude: int, samples: int = 320) -> bytes:
        return b"".join(
            (amplitude if index % 2 == 0 else -amplitude).to_bytes(2, "little", signed=True)
            for index in range(samples)
        )

    readings = [pcm16_mic_level(tone(a)) for a in (0, 200, 800, 1500, 3000, 6000)]
    assert readings == sorted(readings)
    assert readings[0] == 0.0
    assert readings[-1] == pytest.approx(1.0)
    assert pcm16_mic_level(tone(int(MIC_LEVEL_FULL_SCALE) * 5)) == pytest.approx(1.0)


def test_mic_level_ignores_a_half_sample_tail():
    """A trailing odd byte is dropped, not zero-padded into a quiet sample."""
    from app.voice.mic_level import pcm16_mic_level

    full = b"".join((1500).to_bytes(2, "little", signed=True) for _ in range(320))
    assert pcm16_mic_level(full + b"\x7f") == pytest.approx(pcm16_mic_level(full))
    assert pcm16_mic_level(b"\x7f") == 0.0
    assert pcm16_mic_level(b"") == 0.0
