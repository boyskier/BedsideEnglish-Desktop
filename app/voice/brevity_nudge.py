"""Free Talk's mid-session brevity correction, wired into the live voice session.

Port of the brevity-guard hook in Android's ``voice/VoiceManager.kt``
(``onTranscript``): after every *finished partner turn* of a live session, the
session's :class:`app.analysis.free_talk.BrevityGuard` decides whether the turn
ran long, and if so its stage note is seeded into the provider's context as
inert history. The note triggers no reply, never reaches the app transcript, and
so is neither shown to the learner nor graded.

Kept out of ``session_base`` so the UI class only makes one call per partner
turn; everything that decides *whether* and *how* lives here and is testable
without tkinter.
"""
from __future__ import annotations

import asyncio
from typing import Any

from app.voice.scene_transition import NARRATOR_ROLE

#: Transcript roles that are the learner's own turns, never the partner's.
_LEARNER_ROLES = ("user", "doctor")


def is_partner_role(role: str) -> bool:
    """True for a turn spoken by the AI partner (not the learner, not the app's narrator)."""
    return role not in _LEARNER_ROLES and role != NARRATOR_ROLE


def uses_live_model(client: Any) -> bool:
    """False for the scripted mock (dev mode and the keyless demo), which has no context to seed.

    Android gates the hook on ``usesLiveMicrophone`` for the same reason: the
    mock's lines are fixed, so a nudge could not change them and would only burn
    the session's nudge budget.
    """
    if client is None:
        return False
    from app.voice.mock_client import MockVoiceClient

    return not isinstance(client, MockVoiceClient)


def after_partner_turn(
    guard: Any,
    client: Any,
    loop: asyncio.AbstractEventLoop | None,
    role: str,
    text: str,
) -> str | None:
    """Run the guard for one finished transcript turn; return the note that was scheduled, if any.

    ``guard`` is the session's ``BrevityGuard`` (None for every non-Free-Talk
    session, which makes this a no-op), ``client`` the live ``VoiceClient`` and
    ``loop`` the asyncio loop its coroutines run on. Call it from the UI thread
    for every final transcript turn; learner and narrator turns are ignored.

    The seeding itself is fire-and-forget on the voice loop — a failed or
    dropped nudge must never disturb the conversation.
    """
    if guard is None or not is_partner_role(role) or not uses_live_model(client):
        return None
    if loop is None or loop.is_closed():
        return None
    note = guard.on_partner_turn(text)
    if note is None:
        return None
    try:
        asyncio.run_coroutine_threadsafe(
            client.seed_history(turns=[(NARRATOR_ROLE, note)]), loop
        )
    except RuntimeError:
        # The loop closed between the check and the call: the session is ending.
        pass
    return note
