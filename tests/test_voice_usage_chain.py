"""LOG-29d — the exact-usage chain, end to end.

Every link of this chain existed except the one that produced a number.
`INF-01` added the DB columns, `LOG-22` added the type and the pricing, and
`cost_tracker._stored_voice_usage` has read those columns since — its own
docstring said "Populated by the live socket, which is LOG-29". Until then
`voice_usage_exact` was always 0 and every session was priced by reconstructing
context from audio duration.

The golden vectors pin the arithmetic (`gemini_live_usage`). What they cannot
see is whether anything calls it, so that is what these tests are for.
"""
from __future__ import annotations

import queue

import pytest

from app.voice.voice_api_usage import VoiceApiUsage, parse_gemini_live_usage


class _Detail:
    def __init__(self, modality: str, count: int):
        self.modality = modality
        self.token_count = count


class _SdkUsage:
    """Shaped like the google-genai `usage_metadata` object, snake_case and all."""

    prompt_tokens_details = [_Detail("AUDIO", 1200), _Detail("TEXT", 340)]
    response_tokens_details = [_Detail("AUDIO", 880)]
    cache_tokens_details: list = []
    tool_use_prompt_tokens_details = [_Detail("TEXT", 60)]
    prompt_token_count = 1540
    response_token_count = 880
    tool_use_prompt_token_count = 60
    total_token_count = 2480


def test_sdk_object_is_renamed_not_reinterpreted():
    """The Python SDK exposes snake_case attributes over the same JSON Kotlin
    parses directly, so the adapter is a rename. If it silently dropped a
    field, the vectors would still pass — they never see this step."""
    from app.voice.gemini_client import _usage_metadata_to_dict

    wire = _usage_metadata_to_dict(_SdkUsage())
    assert wire["promptTokenCount"] == 1540
    assert wire["toolUsePromptTokenCount"] == 60
    assert wire["promptTokensDetails"] == [
        {"modality": "AUDIO", "tokenCount": 1200},
        {"modality": "TEXT", "tokenCount": 340},
    ]
    parsed = parse_gemini_live_usage(wire, "gemini-3.1-flash-live-preview")
    assert parsed.input_audio_tokens == 1200
    # Tool-use text folds into ordinary input text: same rate, no schema change.
    assert parsed.input_text_tokens == 340 + 60


def test_client_emits_usage_for_a_completed_response():
    """The producer end. Nothing emitted this event before LOG-29d."""
    from app.voice.gemini_client import GeminiLiveClient

    ui_queue = queue.Queue()
    client = GeminiLiveClient(ui_queue)
    client._active_model = "gemini-3.1-flash-live-preview"
    client._emit_usage(_SdkUsage())

    events = []
    while not ui_queue.empty():
        events.append(ui_queue.get_nowait())
    usage_events = [e for e in events if e.get("type") == "usage"]
    assert len(usage_events) == 1
    assert usage_events[0]["usage"].model == "gemini-3.1-flash-live-preview"
    assert usage_events[0]["usage"].provider == "gemini"


def test_a_broken_usage_frame_never_ends_the_session():
    """A missing record costs an estimate; a raised exception costs the learner
    their conversation. The bill is never worth the session."""
    from app.voice.gemini_client import GeminiLiveClient

    class _Exploding:
        @property
        def prompt_tokens_details(self):
            raise RuntimeError("malformed frame")

    ui_queue = queue.Queue()
    client = GeminiLiveClient(ui_queue)
    client._emit_usage(_Exploding())
    client._emit_usage(None)
    assert ui_queue.empty()


def test_records_accumulate_across_turns_and_refuse_to_mix_providers():
    """Gemini Live's prompt counts already include the reprocessed context, so
    the running sum is what the provider bills. Summing a Gemini record into an
    OpenAI one would produce a total no pricing table can price."""
    first = parse_gemini_live_usage({"promptTokenCount": 100, "responseTokenCount": 40}, "m")
    second = parse_gemini_live_usage({"promptTokenCount": 250, "responseTokenCount": 90}, "m")
    total = first + second
    assert total.input_text_tokens == 350
    assert total.output_text_tokens == 130

    with pytest.raises(ValueError):
        first + VoiceApiUsage(provider="openai", model="gpt-realtime")


def test_stored_counts_are_priced_exactly_rather_than_re_estimated(tmp_path, monkeypatch):
    """The consumer end: what `save_voice_usage` writes is what
    `cost_tracker._stored_voice_usage` reads back, with the exactness flag set.
    """
    import os
    import sqlite3

    import config
    from app.db import database, queries

    monkeypatch.setattr(config, "DB_PATH", os.path.join(str(tmp_path), "test.db"))
    conn = sqlite3.connect(config.DB_PATH)
    conn.executescript(database.SCHEMA_SQL)
    conn.commit()
    conn.close()

    session_id = queries.create_session(
        mode="encounter", case_name="Mr. Johnson", case_id="cardio_001",
        eval_template="history_taking", voice_backend="gemini",
        raw_case_json={"id": "cardio_001"}, raw_eval_json=None,
    )
    usage = parse_gemini_live_usage({
        "promptTokensDetails": [{"modality": "AUDIO", "tokenCount": 1200},
                                {"modality": "TEXT", "tokenCount": 340}],
        "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 880}],
        "promptTokenCount": 1540, "responseTokenCount": 880,
    }, "gemini-3.1-flash-live-preview")
    queries.save_voice_usage(session_id, usage)

    from app.analysis.cost_tracker import _stored_voice_usage

    row = queries.get_session(session_id)
    assert row["voice_usage_exact"] == 1
    stored = _stored_voice_usage(dict(row), "gemini")
    assert stored.input_audio_tokens == 1200
    assert stored.input_text_tokens == 340
    assert stored.output_audio_tokens == 880


def test_long_sessions_ask_the_server_to_compress_instead_of_dropping():
    """`contextWindowCompression` is why a 20-minute Survival hangout survives.

    Without it the server ends the session at its default context-bound
    duration cap, mid-sentence, and the learner reads that as the app crashing.
    """
    from google.genai import types

    from app.voice.gemini_client import _build_live_config

    config = _build_live_config(types, "You are a patient.", {"voice_name": "Puck"})
    assert config.context_window_compression is not None
    assert config.context_window_compression.sliding_window is not None


# ── LOG-29e — the OpenAI half of the same chain ──────────────────────────────

class _FakeSocket:
    def __init__(self):
        self.sent = []

    async def send(self, payload):
        import json

        self.sent.append(json.loads(payload))


def test_openai_emits_usage_on_response_done():
    from app.voice.openai_client import OpenAIRealtimeClient

    ui_queue = queue.Queue()
    client = OpenAIRealtimeClient(ui_queue)
    client._active_model = "gpt-realtime"
    client._emit_usage({
        "type": "response.done",
        "response": {"usage": {
            "input_tokens": 900, "output_tokens": 400,
            "input_token_details": {"audio_tokens": 800},
            "output_token_details": {"audio_tokens": 350},
        }},
    })
    events = []
    while not ui_queue.empty():
        events.append(ui_queue.get_nowait())
    usage_events = [e for e in events if e.get("type") == "usage"]
    assert len(usage_events) == 1
    assert usage_events[0]["usage"].provider == "openai"
    assert usage_events[0]["usage"].input_audio_tokens == 800


def test_a_response_done_without_usage_emits_nothing():
    """A frame with no usage is not a turn that cost nothing."""
    from app.voice.openai_client import OpenAIRealtimeClient

    ui_queue = queue.Queue()
    client = OpenAIRealtimeClient(ui_queue)
    client._emit_usage({"type": "response.done"})
    assert ui_queue.empty()


def test_openai_manual_turn_end_commits_then_asks_for_an_answer():
    """The escape hatch for noisy rooms and VAD misses.

    Both frames matter and in this order: the commit creates the learner's
    audio item and its transcription, and `response.create` is the separate
    request to answer now rather than at the next VAD boundary. This was
    Gemini-only on the desktop until LOG-29e.
    """
    import asyncio

    from app.voice.openai_client import OpenAIRealtimeClient

    client = OpenAIRealtimeClient(queue.Queue())
    client._running = True
    client._ws = _FakeSocket()
    assert asyncio.run(client.end_input_turn()) is True
    assert [f["type"] for f in client._ws.sent] == [
        "input_audio_buffer.commit", "response.create",
    ]


def test_openai_typed_turn_is_a_learner_turn_then_a_request_to_answer():
    import asyncio

    from app.voice.openai_client import OpenAIRealtimeClient

    client = OpenAIRealtimeClient(queue.Queue())
    client._running = True
    client._ws = _FakeSocket()
    asyncio.run(client.send_text("  When did the pain start?  "))
    assert [f["type"] for f in client._ws.sent] == [
        "conversation.item.create", "response.create",
    ]
    item = client._ws.sent[0]["item"]
    assert item["role"] == "user"
    assert item["content"][0]["text"] == "When did the pain start?"


def test_a_dead_socket_swallows_typed_turns_rather_than_raising():
    import asyncio

    from app.voice.openai_client import OpenAIRealtimeClient

    client = OpenAIRealtimeClient(queue.Queue())
    assert asyncio.run(client.send_text("hello")) is None
    assert asyncio.run(client.end_input_turn()) is False
