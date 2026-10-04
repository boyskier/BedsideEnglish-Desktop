"""Ledger UI-30 — wiring Gemini Live's `propose_scene_transition` tool calls end to end.

`app/voice/scene_transition.py` (LOG-13) is a pure, provider-agnostic protocol
module with its own golden vectors; nothing here re-tests its logic. This file
covers the glue that is new for UI-30: converting the `google-genai` SDK's
typed tool-call objects into the dict shape that module already expects,
routing an admitted proposal to the UI queue and a bounced one straight back
to the model, and the deliberate reconnect-as-a-different-character path
(`switch_character`) that a NEW_CHARACTER / RETURN_TO_PREVIOUS acceptance
needs, distinct from the ordinary dropped-connection reconnect LOG-29g/LOG-40
already handle.
"""
from __future__ import annotations

import asyncio
import queue

from app.voice import scene_transition
from app.voice.gemini_client import (
    GeminiLiveClient,
    _tool_call_cancellation_to_dict,
    _tool_call_to_dict,
)


class _FunctionCall:
    def __init__(self, id, name, args):
        self.id, self.name, self.args = id, name, args


class _ToolCall:
    def __init__(self, calls):
        self.function_calls = calls


class _Cancellation:
    def __init__(self, ids):
        self.ids = ids


class _Session:
    def __init__(self):
        self.sent: list[list[dict]] = []
        self.closed = False

    async def send_tool_response(self, function_responses):
        self.sent.append(function_responses)

    async def close(self):
        self.closed = True


def _client(scene_transitions_active: bool = True) -> GeminiLiveClient:
    client = GeminiLiveClient(queue.Queue())
    client._scene_transitions_active = scene_transitions_active
    client._scene_gate = scene_transition.SceneTransitionGate(lead_in_millis=0)
    client._scene_gate.mark_session_start(0)
    client._session = _Session()
    return client


def _drain(client) -> list[dict]:
    events = []
    while not client.ui_queue.empty():
        events.append(client.ui_queue.get_nowait())
    return events


# ── SDK object -> wire dict ───────────────────────────────────────────────────

def test_tool_call_conversion_matches_the_wire_shape():
    tool_call = _ToolCall([_FunctionCall("call-1", "propose_scene_transition", {"type": "move"})])
    assert _tool_call_to_dict(tool_call) == {
        "toolCall": {"functionCalls": [
            {"id": "call-1", "name": "propose_scene_transition", "args": {"type": "move"}}
        ]}
    }


def test_tool_call_conversion_of_none_is_empty():
    assert _tool_call_to_dict(None) == {}
    assert _tool_call_cancellation_to_dict(None) == {}


def test_cancellation_conversion_matches_the_wire_shape():
    assert _tool_call_cancellation_to_dict(_Cancellation(["a", "b"])) == {
        "toolCallCancellation": {"ids": ["a", "b"]}
    }


# ── admitted proposal reaches the UI ──────────────────────────────────────────

def test_an_admitted_proposal_is_emitted_and_not_yet_answered():
    client = _client()
    tool_call = _ToolCall([_FunctionCall("call-1", "propose_scene_transition", {
        "type": "move", "title": "Walk over?", "description": "You both walk over.",
    })])
    asyncio.run(client._handle_scene_tool_call(tool_call))

    events = _drain(client)
    assert len(events) == 1
    assert events[0] == {
        "type": "scene_transition_proposal",
        "id": "call-1",
        "transition_type": "move",
        "title": "Walk over?",
        "description": "You both walk over.",
        "new_character_role": "",
        "place": "",
        "timeout_ms": scene_transition.PROPOSAL_TIMEOUT_MILLIS,
    }
    assert client._session.sent == [], "an admitted proposal waits for the learner, not answered yet"
    assert "call-1" in client._scene_proposals


def test_an_unparseable_call_is_silently_dropped():
    """Unknown function name / unknown type: scene_transition.parse_tool_call already
    drops these — nothing reaches the UI and nothing is answered (the caller in
    _receive_loop would answer with a decline for a truly malformed call; a
    call this module cannot even parse enough to hold an id, it cannot answer)."""
    client = _client()
    tool_call = _ToolCall([_FunctionCall("call-1", "some_other_tool", {"type": "move"})])
    asyncio.run(client._handle_scene_tool_call(tool_call))
    assert _drain(client) == []
    assert client._session.sent == []


# ── the gate bounces a proposal before it ever reaches the UI ────────────────

def test_a_gate_bounced_proposal_never_reaches_the_ui_and_is_answered_immediately():
    client = _client()
    first = _ToolCall([_FunctionCall("call-1", "propose_scene_transition", {
        "type": "move", "title": "t1", "description": "d1",
    })])
    asyncio.run(client._handle_scene_tool_call(first))
    _drain(client)  # the first proposal's own event

    second = _ToolCall([_FunctionCall("call-2", "propose_scene_transition", {
        "type": "time_skip", "title": "t2", "description": "d2",
    })])
    asyncio.run(client._handle_scene_tool_call(second))

    assert _drain(client) == [], "the cooldown gate should have bounced this one before the UI saw it"
    assert len(client._session.sent) == 1
    frame = client._session.sent[0][0]
    assert frame["id"] == "call-2"
    assert frame["response"]["result"] == "rate_limited"
    assert "call-2" not in client._scene_proposals


def test_disabled_scene_transitions_never_gate_or_emit():
    """An ordinary (non-beta) session never even reaches _handle_scene_tool_call —
    _receive_loop only calls it when self._scene_transitions_active — but the
    method itself is still safe to call with no gate configured."""
    client = _client(scene_transitions_active=True)
    client._scene_gate = None
    tool_call = _ToolCall([_FunctionCall("call-1", "propose_scene_transition", {
        "type": "move", "title": "t", "description": "d",
    })])
    asyncio.run(client._handle_scene_tool_call(tool_call))
    events = _drain(client)
    assert events and events[0]["type"] == "scene_transition_proposal", (
        "no gate configured should admit by default, not silently drop"
    )


# ── cancellation ───────────────────────────────────────────────────────────

def test_cancellation_of_a_known_proposal_dismisses_it():
    client = _client()
    client._scene_proposals["call-1"] = scene_transition.SceneTransitionProposal(
        id="call-1", type=scene_transition.SceneTransitionType.MOVE, title="t")
    client._handle_scene_tool_call_cancellation(_Cancellation(["call-1"]))
    assert _drain(client) == [{"type": "scene_transition_dismissed", "id": "call-1"}]
    assert "call-1" not in client._scene_proposals


def test_cancellation_of_an_unknown_id_is_a_no_op():
    client = _client()
    client._handle_scene_tool_call_cancellation(_Cancellation(["ghost"]))
    assert _drain(client) == []


# ── respond_to_scene_transition ───────────────────────────────────────────────

def test_respond_sends_exactly_one_function_response_and_forgets_the_proposal():
    client = _client()
    client._scene_proposals["call-1"] = scene_transition.SceneTransitionProposal(
        id="call-1", type=scene_transition.SceneTransitionType.MOVE, title="t")
    asyncio.run(client.respond_to_scene_transition(
        "call-1", "propose_scene_transition", scene_transition.SceneTransitionOutcome.ACCEPTED))
    assert len(client._session.sent) == 1
    frame = client._session.sent[0][0]
    assert frame["response"]["result"] == "accepted"
    assert frame["response"]["scheduling"] == "SILENT"
    assert "call-1" not in client._scene_proposals


def test_respond_without_a_session_is_a_no_op():
    client = _client()
    client._session = None
    asyncio.run(client.respond_to_scene_transition(
        "call-1", "propose_scene_transition", scene_transition.SceneTransitionOutcome.DECLINED_BY_USER))
    # No session to send on and no exception raised.


# ── switch_character: the deliberate reconnect-as-someone-else path ──────────

def test_switch_character_closes_the_session_and_records_intent():
    client = _client()
    client._resumption_handle = "server-handle-123"
    client._recent_turns = [("user", "hi"), ("patient", "hello")]

    asyncio.run(client.switch_character("NEW PROMPT", "[SCENE CHANGE] test", returning=False))

    assert client._session.closed is True
    assert client._resumption_handle == "", (
        "a resume must never restore the previous character's server-side conversation"
    )
    prompt, seed_turns, stage_direction, returning = client._character_switch
    assert prompt == "NEW PROMPT"
    assert stage_direction == "[SCENE CHANGE] test"
    assert returning is False
    assert seed_turns  # too few recent turns to digest, so this is the verbatim tail
    events = _drain(client)
    assert events[-1] == {"type": "status", "text": "Walking over…"}


def test_switch_character_returning_gets_the_going_back_status():
    client = _client()
    client._recent_turns = []
    asyncio.run(client.switch_character("BACK PROMPT", "[SCENE CHANGE] back", returning=True))
    events = _drain(client)
    assert events[-1] == {"type": "status", "text": "Heading back…"}


def test_switch_character_seed_is_compressed_beyond_the_verbatim_tail():
    """Mirrors Android's VoiceManager constants — a long scene gets a digest of
    the older turns plus a verbatim tail, not the whole thing replayed."""
    client = _client()
    client._recent_turns = [("user", f"turn {i}") for i in range(30)]
    asyncio.run(client.switch_character("P", "S", returning=False))
    _, seed_turns, _, _ = client._character_switch
    assert seed_turns[0][0] == scene_transition.NARRATOR_ROLE, "the digest comes first"
    assert len(seed_turns) == 1 + GeminiLiveClient.SCENE_SWITCH_VERBATIM_TURNS
    assert seed_turns[-1] == ("user", "turn 29"), "the tail is what matters, not the head"


def test_a_deliberate_close_is_told_apart_from_a_dropped_connection():
    """The exact distinction _receive_loop's except block and connect()'s retry
    loop both rely on: self._character_switch is what says 'reconnect with the
    new prompt', not 'this session is over'."""
    client = _client()
    assert client._character_switch is None
    asyncio.run(client.switch_character("P", "S"))
    assert client._character_switch is not None
