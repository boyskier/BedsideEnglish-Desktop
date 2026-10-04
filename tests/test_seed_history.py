"""LOG-40 — what a reconnect tells the model it missed.

LOG-29g made a dropped socket reconnect instead of ending the session, and
opted into Gemini's server-side session resumption so the model keeps its
context. Resumption is not guaranteed, though: the handle can expire, or the
server can simply never issue one. Landing in that case without a fallback
gives the learner a patient who has forgotten the entire conversation, which is
worse than the session ending — at least an ended session is honest about it.

The one flag that matters here is `turn_complete=False`. This has to make the
history *available*, not ask the model to respond to it.
"""
from __future__ import annotations

import asyncio
import queue

from app.voice.gemini_client import GeminiLiveClient
from app.voice.scene_transition import NARRATOR_ROLE


class _Session:
    def __init__(self, fail: bool = False):
        self.sent: list[dict] = []
        self._fail = fail

    async def send_client_content(self, turns=None, turn_complete=True):
        if self._fail:
            raise ConnectionError("socket died mid-seed")
        self.sent.append({"turns": turns, "turn_complete": turn_complete})


def _client(turns: list[tuple[str, str]], session=None) -> GeminiLiveClient:
    client = GeminiLiveClient(queue.Queue())
    client._recent_turns = list(turns)
    client._session = session if session is not None else _Session()
    return client


def test_history_is_seeded_without_asking_for_a_reply():
    """`turn_complete=True` would have the patient answer the learner's last
    question a second time, immediately, unprompted."""
    client = _client([("user", "When did the pain start?"), ("patient", "Since this morning.")])
    assert asyncio.run(client.seed_history()) is True

    frame = client._session.sent[0]
    assert frame["turn_complete"] is False
    assert [turn["role"] for turn in frame["turns"]] == ["user", "model"]
    assert frame["turns"][0]["parts"][0]["text"] == "When did the pain start?"


def test_the_narrator_rides_the_user_side():
    """Stage directions are instructions handed to the actor, not lines the
    character spoke. As a "model" turn the character would read its own stage
    directions aloud as past dialogue."""
    client = _client([
        (NARRATOR_ROLE, "You are both now at the information desk."),
        ("patient", "Okay, here we are."),
        ("doctor", "So, you were saying?"),
    ])
    asyncio.run(client.seed_history())
    assert [t["role"] for t in client._session.sent[0]["turns"]] == ["user", "model", "user"]


def test_blank_turns_are_not_history():
    client = _client([("user", "   "), ("patient", ""), ("user", "Real question?")])
    asyncio.run(client.seed_history())
    turns = client._session.sent[0]["turns"]
    assert len(turns) == 1
    assert turns[0]["parts"][0]["text"] == "Real question?"


def test_nothing_to_replay_sends_nothing():
    """An empty client-content frame is a request the model has to interpret."""
    client = _client([])
    assert asyncio.run(client.seed_history()) is False
    assert client._session.sent == []

    blank = _client([("user", "  "), ("patient", "")])
    assert asyncio.run(blank.seed_history()) is False
    assert blank._session.sent == []


def test_a_long_session_replays_only_its_recent_turns():
    """Re-sending an hour of conversation is paid for again as input tokens."""
    client = _client([("user", f"turn {i}") for i in range(60)])
    asyncio.run(client.seed_history())
    turns = client._session.sent[0]["turns"]
    assert len(turns) == GeminiLiveClient.SEED_HISTORY_TURNS
    assert turns[-1]["parts"][0]["text"] == "turn 59", "the tail is what matters, not the head"


def test_the_buffer_itself_stays_bounded():
    """Otherwise a two-hour session holds every turn twice: once in the DB and
    once here."""
    client = _client([])
    for index in range(200):
        client._remember_turn("user", f"turn {index}")
    assert len(client._recent_turns) == GeminiLiveClient.SEED_HISTORY_TURNS
    assert client._recent_turns[-1] == ("user", "turn 199")


def test_a_failed_seed_does_not_end_the_session():
    """A reconnect that cannot re-seed is still a reconnect. Less context is
    worse than full history and far better than a dead session."""
    client = _client([("user", "Hello?")], session=_Session(fail=True))
    assert asyncio.run(client.seed_history()) is False
    diags = []
    while not client.ui_queue.empty():
        diags.append(client.ui_queue.get_nowait())
    assert any(d.get("event") == "seed_history_failed" for d in diags)


def test_seeding_without_a_session_is_a_no_op():
    client = GeminiLiveClient(queue.Queue())
    client._recent_turns = [("user", "Hello?")]
    client._session = None
    assert asyncio.run(client.seed_history()) is False


def test_explicit_turns_override_the_remembered_ones():
    client = _client([("user", "remembered")])
    asyncio.run(client.seed_history([("patient", "handed in")]))
    turns = client._session.sent[0]["turns"]
    assert turns[0]["parts"][0]["text"] == "handed in"
    assert turns[0]["role"] == "model"


def test_the_replay_window_is_a_stated_number():
    """Every other test here reads the constant symbolically, so none of them
    would notice it being retuned. Twenty turns is roughly the last few minutes
    of an exchange: enough for the model to pick the thread back up, short
    enough that a reconnect is not billed for the whole session again."""
    assert GeminiLiveClient.SEED_HISTORY_TURNS == 20
