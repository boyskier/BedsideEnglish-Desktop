"""LOG-29g — how long to wait before trying the socket again, and what to say.

Port of the reconnect half of Android ``voice/VoiceManager.onConnectionLost``.
The schedule itself lives in :mod:`app.voice.session_safety` (ported in
LOG-29a); this module is the arithmetic and the copy that were still only in
Kotlin.

**Why the wording is part of the port.** A dropped socket is the moment a
learner is most likely to think the app has crashed and their work is gone. The
Android status line answers that before it says anything else — "your transcript
is safe" — because every turn is persisted as it arrives, and the learner has no
way to know that. A message that only names the exception ("Reconnecting…
(ConnectionClosedError)") tells them nothing they can use.
"""
from __future__ import annotations

from app.voice.session_safety import (
    RECONNECT_BASE_DELAY_MILLIS,
    RECONNECT_MAX_ATTEMPTS,
    RECONNECT_MAX_DELAY_MILLIS,
)

#: How long to wait for the provider's own readiness signal after a reconnect's
#: `connect()` returns. `connect()` returning is not proof the session is
#: usable — for the socket-based providers it returns as soon as the socket
#: object exists, long before the setup round trip completes.
RECONNECT_READY_TIMEOUT_MILLIS = 10_000


def delay_before_attempt(attempt: int) -> int:
    """Milliseconds to wait before `attempt` (1-based), doubling and capped.

    1s, 2s, 4s, 8s, 16s — then held at 16s. Attempts at or below zero are
    treated as the first attempt rather than waiting a fraction of a second:
    a caller that miscounts should back off too much, not too little.
    """
    steps = max(0, int(attempt) - 1)
    delay = RECONNECT_BASE_DELAY_MILLIS * (2 ** steps)
    return min(delay, RECONNECT_MAX_DELAY_MILLIS)


def backoff_schedule() -> list[int]:
    """The whole schedule, for tests and for anyone reading the ledger."""
    return [delay_before_attempt(n) for n in range(1, RECONNECT_MAX_ATTEMPTS + 1)]


def attempt_status(attempt: int) -> str:
    """What the learner sees while a retry is pending."""
    return (
        "Connection lost — your transcript is safe. Retrying… "
        f"(attempt {attempt} of {RECONNECT_MAX_ATTEMPTS})"
    )


def exhausted_status() -> str:
    """What the learner sees when every attempt has failed.

    Deliberately not an apology: it says what still works. The transcript is on
    disk, so ending the session and analysing what they have is a real option
    and the message names it.
    """
    return (
        f"Couldn't reconnect after {RECONNECT_MAX_ATTEMPTS} attempts. "
        "Your transcript is saved — end the session to analyze what you have."
    )


def is_reconnect_status(text: str) -> bool:
    """True for a "status" event carrying :func:`attempt_status`'s text.

    UI-18's turn-state badge needs to tell "reconnecting" apart from a normal
    "listening" status — both currently arrive as the same ``status`` event
    type, distinguished only by wording. Matches on the fixed lead-in rather
    than the full (attempt-numbered) string.
    """
    return (text or "").startswith("Connection lost —")


def is_exhausted_message(text: str) -> bool:
    """True for an "error" event carrying :func:`exhausted_status`'s text."""
    return (text or "").startswith("Couldn't reconnect after")


def should_retry(attempt: int, running: bool, normal_closure: bool) -> bool:
    """Whether one more attempt is warranted.

    A closure we asked for is not a failure: "End & Analyze" closes the socket
    deliberately, and retrying it would reopen a session the learner just
    finished.
    """
    if not running or normal_closure:
        return False
    return int(attempt) < RECONNECT_MAX_ATTEMPTS
