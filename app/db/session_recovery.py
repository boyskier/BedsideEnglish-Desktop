"""INF-02 — decide whether an un-analyzed session still deserves a recovery offer.

Port of Android `db/SessionRecovery.kt`. Consumes the ``end_reason`` column added
by INF-01.

Before ``end_reason`` existed, "was this session finished?" was answered by a
single heuristic - is ``summary_feedback`` blank - which cannot tell four very
different situations apart, because all four leave the analysis columns empty:

  * the process died mid-conversation (crash, force quit, power loss),
  * the learner asked for analysis and the analysis call failed,
  * the learner explicitly chose "discard without analyzing",
  * the learner explicitly chose "skip analysis, keep the transcript".

Only the first two are accidents worth offering to recover. The last two are
decisions the learner already made, and re-asking about them on the next launch
reads as the app ignoring the button they pressed.

Pure and clock-injected, so the rules are testable without a database.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping

#: Set at draft insert. A row still holding this was never ended by any code
#: path - i.e. the process died with the conversation open.
IN_PROGRESS = "in_progress"

#: Analysis ran and produced feedback.
COMPLETED = "completed"

#: The learner asked for analysis; the provider call threw. "Analyze" is a real retry.
ANALYSIS_FAILED = "analysis_failed"

#: The learner chose "Discard without analyzing" (or backed out of a lab).
DISCARDED = "discarded"

#: The learner chose "Skip analysis, keep the transcript".
KEPT_UNANALYZED = "kept_unanalyzed"

#: The only two reasons that may raise an unprompted recovery offer.
RECOVERABLE = frozenset({IN_PROGRESS, ANALYSIS_FAILED})

#: Learner turns below which a session is an abandoned start, not an interrupted attempt.
MIN_LEARNER_TURNS = 4

#: How long an interrupted session stays worth interrupting the dashboard about.
MAX_AGE = timedelta(hours=24)


def _get(session: Mapping[str, Any] | Any, key: str, default: Any = None) -> Any:
    """Read a column from either a dict or a sqlite3.Row."""
    try:
        value = session[key]
    except (KeyError, IndexError, TypeError):
        return default
    return default if value is None else value


def parse_created_at(created_at: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(created_at).strip())
    except (TypeError, ValueError):
        return None


def age_of(session, now: datetime) -> timedelta | None:
    """Age of *session* at *now*, or None if its timestamp cannot be read. May be negative."""
    created = parse_created_at(_get(session, "created_at", ""))
    if created is None:
        return None
    if created.tzinfo is not None:
        created = created.replace(tzinfo=None)
    return now - created


def is_recoverable(session, now: datetime) -> bool:
    if _get(session, "deleted_at") is not None:
        return False
    if str(_get(session, "summary_feedback", "") or "").strip():
        return False
    if str(_get(session, "end_reason", IN_PROGRESS)) not in RECOVERABLE:
        return False
    try:
        turns = int(_get(session, "learner_turn_count", 0) or 0)
    except (TypeError, ValueError):
        return False
    if turns < MIN_LEARNER_TURNS:
        return False
    age = age_of(session, now)
    if age is None:
        return False
    # A negative age (clock moved backwards, timezone change) is treated as
    # fresh rather than as a reason to hide a session the learner may genuinely
    # have just lost.
    return age <= MAX_AGE


def first_recoverable(
    sessions: Iterable,
    dismissed_ids: set,
    now: datetime,
):
    """The newest session worth offering, skipping any the learner already closed.

    *sessions* is expected newest-first, as ``list_sessions`` returns it.
    """
    dismissed_ids = dismissed_ids or set()
    for session in sessions or []:
        if _get(session, "id") in dismissed_ids:
            continue
        if is_recoverable(session, now):
            return session
    return None
