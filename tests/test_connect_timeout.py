"""LOG-39 — a server that goes silent must not hold the session open forever.

The desktop already had send timeouts and a candidate-model fallback chain. The
fallback only ever fired on *exceptions*, though, so a server that accepted the
socket and then said nothing — never answering the setup message, never closing —
left the learner on "Connecting…" with no way out but cancelling, and nothing in
the log to explain it. Android bounds the same window with a 10s socket-upgrade
watchdog and an 8s setup watchdog, and moves to the next candidate model.

Silence is the hard case precisely because it raises nothing.
"""
from __future__ import annotations

import asyncio
import queue
from unittest.mock import MagicMock, patch

import pytest


def _drain(ui_queue: queue.Queue) -> list[dict]:
    events = []
    while not ui_queue.empty():
        events.append(ui_queue.get_nowait())
    return events


class _SilentConnect:
    """Accepts the connection and then never finishes the handshake."""

    def __init__(self, forever: float = 3600.0):
        self._forever = forever

    async def __aenter__(self):
        await asyncio.sleep(self._forever)
        raise AssertionError("unreachable: the wait should have been bounded")

    async def __aexit__(self, *_exc):
        return False


def test_a_silent_gemini_server_moves_on_to_the_next_candidate():
    from app.voice.gemini_client import GeminiLiveClient

    ui_queue = queue.Queue()
    client = GeminiLiveClient(ui_queue)
    tried: list[str] = []

    fake = MagicMock()

    def _connect(model, config):
        tried.append(model)
        return _SilentConnect()

    fake.aio.live.connect.side_effect = _connect
    client._candidate_models = lambda: ["first-model", "second-model"]

    slept: list[float] = []
    real_wait_for = asyncio.wait_for

    async def instant_wait_for(awaitable, timeout=None):
        slept.append(timeout)
        # Drive the real code path, just without the wall-clock wait.
        return await real_wait_for(awaitable, timeout=0.05)

    async def run():
        with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}):
            with patch("google.genai.Client", return_value=fake):
                with patch("asyncio.wait_for", instant_wait_for):
                    await client.connect("prompt", {})

    asyncio.run(run())

    assert tried == ["first-model", "second-model"], \
        "a silent server must not pin the session to one candidate"
    from app.voice.gemini_client import CONNECT_TIMEOUT_SECONDS
    assert slept and slept[0] == CONNECT_TIMEOUT_SECONDS

    events = _drain(ui_queue)
    assert [e for e in events if e.get("event") == "connect_timeout"], \
        "the timeout must leave a diagnostic trace"
    errors = [e for e in events if e.get("type") == "error"]
    assert errors, "exhausting every candidate has to reach the learner"
    assert "did not become usable" in errors[-1]["message"]


def test_the_bound_covers_the_handshake_and_not_the_conversation():
    """Wrapping the whole `async with` would cut a healthy session off.

    A learner in a good session must never be disconnected at eighteen
    seconds because the timeout was placed around the wrong scope.
    """
    import inspect

    from app.voice import gemini_client

    source = inspect.getsource(gemini_client.GeminiLiveClient.connect)
    assert "enter_async_context" in source, \
        "the timeout should bound entry into the session, not its lifetime"
    assert "await asyncio.wait_for(\n                            self._receive_loop" not in source


def test_the_openai_upgrade_is_bounded_too():
    from app.voice.openai_client import CONNECT_TIMEOUT_SECONDS, OpenAIRealtimeClient

    ui_queue = queue.Queue()
    client = OpenAIRealtimeClient(ui_queue)
    seen: list[float] = []
    real_wait_for = asyncio.wait_for

    async def instant_wait_for(awaitable, timeout=None):
        seen.append(timeout)
        return await real_wait_for(awaitable, timeout=0.05)

    real_sleep = asyncio.sleep

    async def instant_sleep(_seconds):
        await real_sleep(0)

    async def run():
        with patch.dict("os.environ", {"OPENAI_API_KEY": "k"}):
            with patch("websockets.connect", return_value=_SilentConnect()):
                with patch("asyncio.wait_for", instant_wait_for):
                    # Without this the retry schedule really waits 31 seconds.
                    with patch("asyncio.sleep", instant_sleep):
                        await client.connect("prompt", {})

    asyncio.run(run())
    assert seen and seen[0] == CONNECT_TIMEOUT_SECONDS


def test_the_two_bounds_are_stated_and_not_more_impatient_than_android():
    """Android allows 10s for the upgrade plus 8s for setup, per candidate."""
    from app.voice.gemini_client import CONNECT_TIMEOUT_SECONDS as gemini_bound
    from app.voice.openai_client import CONNECT_TIMEOUT_SECONDS as openai_bound

    assert gemini_bound == pytest.approx(18.0), \
        "the SDK does upgrade and setup in one call, so the bound is their sum"
    assert openai_bound == pytest.approx(10.0)
