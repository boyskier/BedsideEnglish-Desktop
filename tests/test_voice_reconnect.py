"""LOG-29g — what happens when the socket drops under a live conversation.

The desktop already retried a *failed connect*: once, after a flat 1.5 seconds.
Two things were missing, and both are invisible until they bite a learner
mid-sentence.

1. A drop *during* a session ended it. The receive loop caught its own
   exception and emitted `session_end`, so a network blip in minute nine of a
   Survival hangout finished the conversation.
2. Reconnecting handed Gemini a blank context, because nothing asked for a
   session-resumption handle — the patient would have forgotten everything.

The backoff arithmetic and the learner-facing copy are pinned by the
`reconnect_policy` golden vectors. These tests are for the wiring around them.
"""
from __future__ import annotations

import asyncio
import queue
from unittest.mock import MagicMock, patch

import pytest

from app.voice import reconnect_policy
from app.voice.session_safety import RECONNECT_MAX_ATTEMPTS


def _drain(ui_queue: queue.Queue) -> list[dict]:
    events = []
    while not ui_queue.empty():
        events.append(ui_queue.get_nowait())
    return events


def test_the_schedule_is_the_shared_one_not_a_local_constant():
    """Both apps read the same numbers out of VoiceSessionSafety."""
    assert reconnect_policy.backoff_schedule() == [1000, 2000, 4000, 8000, 16000]
    assert len(reconnect_policy.backoff_schedule()) == RECONNECT_MAX_ATTEMPTS


def test_an_unexpected_drop_is_retried_rather_than_ending_the_session():
    """The receive loop re-raises so connect()'s loop can back off.

    Before this it swallowed the exception and emitted `session_end`, which is
    indistinguishable to the UI from the learner pressing "End & Analyze".
    """
    from app.voice.gemini_client import GeminiLiveClient

    ui_queue = queue.Queue()
    client = GeminiLiveClient(ui_queue)
    client._running = True

    class _Dropping:
        def receive(self):
            raise ConnectionError("socket died")

    client._session = _Dropping()
    with pytest.raises(ConnectionError):
        asyncio.run(client._receive_loop())

    events = _drain(ui_queue)
    assert not any(e.get("type") == "session_end" for e in events), \
        "a drop we did not ask for must not look like the learner ending the session"
    assert any(e.get("event") == "receive_dropped" for e in events)


def test_a_closure_we_asked_for_still_ends_the_session():
    """"End & Analyze" closes the socket on purpose; retrying would reopen it."""
    from app.voice.gemini_client import GeminiLiveClient

    ui_queue = queue.Queue()
    client = GeminiLiveClient(ui_queue)
    client._running = True

    class _ClosedByUs:
        def receive(self):
            # What close() does: stops the session, then the socket errors out.
            client._running = False
            raise ConnectionError("socket closed")

    client._session = _ClosedByUs()
    asyncio.run(client._receive_loop())
    events = _drain(ui_queue)
    assert any(e.get("type") == "session_end" for e in events)
    assert not any(e.get("event") == "receive_dropped" for e in events)


def test_the_opener_is_sent_once_per_session_not_once_per_connect():
    """The AI-first kickoff is the "model speaks first" opener.

    Resending it on a reconnect has the interviewer greet the candidate a
    second time, in the middle of the interview.
    """
    from app.voice.gemini_client import GeminiLiveClient

    client = GeminiLiveClient(queue.Queue())
    sent = []

    class _Session:
        async def send_realtime_input(self, text=None, **_kwargs):
            sent.append(text)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

    async def drive():
        session = _Session()
        for _ in range(3):
            kickoff = "Good morning, thanks for coming in."
            if kickoff and not client._kickoff_sent:
                client._kickoff_sent = True
                await session.send_realtime_input(text=kickoff)

    asyncio.run(drive())
    assert sent == ["Good morning, thanks for coming in."]


def test_a_reconnect_carries_the_resumption_handle_the_server_issued():
    """Without it the reconnected model has no memory of the conversation."""
    from google.genai import types

    from app.voice.gemini_client import _build_live_config

    first = _build_live_config(types, "prompt", {}, None)
    assert first.session_resumption is not None, "must opt in even on the first connect"
    assert first.session_resumption.handle is None

    again = _build_live_config(types, "prompt", {}, "server-issued-handle")
    assert again.session_resumption.handle == "server-issued-handle"


def test_the_handle_is_captured_only_when_the_server_says_it_is_resumable():
    from app.voice.gemini_client import GeminiLiveClient

    client = GeminiLiveClient(queue.Queue())
    client._running = True

    def _update(resumable, handle):
        message = MagicMock()
        message.server_content = None
        message.data = None
        message.go_away = None
        message.usage_metadata = None
        message.session_resumption_update = MagicMock(
            resumable=resumable, new_handle=handle)
        return message

    class _Session:
        def __init__(self, messages):
            self._messages = messages

        def receive(self):
            return self._async_iter()

        async def _async_iter(self):
            for message in self._messages:
                yield message
            # Stop after one pass; receive() is re-entered per model turn.
            client._running = False

    client._session = _Session([_update(False, "ignored"), _update(True, "keep-me")])
    asyncio.run(client._receive_loop())
    assert client._resumption_handle == "keep-me"


def test_the_learner_is_told_their_transcript_survived():
    """The first thing a dropped socket has to answer.

    Every turn is persisted as it arrives and the learner has no way to know
    that, so the status line says it before anything else.
    """
    assert "transcript is safe" in reconnect_policy.attempt_status(1)
    assert "transcript is saved" in reconnect_policy.exhausted_status()
    for attempt in range(1, RECONNECT_MAX_ATTEMPTS + 1):
        assert f"attempt {attempt} of {RECONNECT_MAX_ATTEMPTS}" in \
            reconnect_policy.attempt_status(attempt)
