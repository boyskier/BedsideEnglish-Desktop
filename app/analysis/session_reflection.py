"""LOG-18 — post-session reflection, opened by a learning event rather than a timer.

Port of Android `analysis/SessionReflection.kt`.

The design decision worth preserving: a *meaningful learning event* chooses whether
the card opens itself — a repeat of a case they have already attempted, a mode they
have never tried, or a score that moved sharply against their own baseline. The
time and session guards only stop otherwise-useful prompts from turning into survey
fatigue; they never trigger a prompt on their own.

Sessions arrive newest-first, as dict rows from `queries.list_sessions`.
"""
from __future__ import annotations

import datetime
import json
from typing import Any

HISTORY_KEY = "session_reflection_history"
LAST_AUTO_DATE_KEY = "session_reflection_last_auto_date"
LAST_AUTO_SESSION_KEY = "session_reflection_last_auto_session"

AUTO_COOLDOWN_DAYS = 7
MIN_SESSIONS_BETWEEN_AUTO_PROMPTS = 2
PERFORMANCE_SHIFT_POINTS = 15.0

FEELINGS = ("stuck", "effortful", "comfortable")

REASON_RETRY = "retry"
REASON_NEW_MODE = "new_mode"
REASON_PERFORMANCE_SHIFT = "performance_shift"

_EXCLUDED_BACKENDS = {"demo", "imported"}

_CLINICAL_SCORE_KEYS = (
    "grammar_score", "medical_accuracy_score", "clinical_reasoning_score",
    "professionalism_score", "fluency_score",
)
# Everyday rubrics do not score professionalism, so including it would average in a
# zero and make every everyday session look like a performance drop.
_EVERYDAY_SCORE_KEYS = (
    "grammar_score", "medical_accuracy_score", "clinical_reasoning_score", "fluency_score",
)


def feeling_from_wire_name(value: str | None) -> str | None:
    return value if value in FEELINGS else None


def _is_meaningful_analyzed_session(session: dict[str, Any]) -> bool:
    return (
        session.get("deleted_at") is None
        and bool(str(session.get("raw_claude_response") or "").strip())
        and int(session.get("learner_turn_count") or 0) > 0
        and session.get("voice_backend") not in _EXCLUDED_BACKENDS
    )


def _same_mode(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return (
        str(left.get("mode") or "").lower() == str(right.get("mode") or "").lower()
        and left.get("analysis_domain") == right.get("analysis_domain")
    )


def _overall_score(session: dict[str, Any]) -> float:
    keys = (
        _EVERYDAY_SCORE_KEYS
        if session.get("analysis_domain") == "everyday"
        else _CLINICAL_SCORE_KEYS
    )
    scores = [float(session.get(key) or 0.0) for key in keys]
    return sum(scores) / len(scores)


def automatic_prompt_reason(
    sessions_newest_first: list[dict[str, Any]],
    current_session_id: int,
    last_auto_date_iso: str,
    last_auto_session_id: int,
    today: datetime.date | None = None,
) -> str | None:
    """Which learning event justifies opening the card, or None to stay quiet."""
    today = today or datetime.date.today()
    analyzed = [s for s in sessions_newest_first if _is_meaningful_analyzed_session(s)]
    current = next((s for s in analyzed if s.get("id") == current_session_id), None)
    if current is None:
        return None
    previous = [s for s in analyzed if s.get("id") != current.get("id")]

    # Never add another first-run demand, and never open more than once in seven days.
    if not last_auto_date_iso.strip():
        if len(analyzed) < 3:
            return None
    else:
        try:
            last_date = datetime.date.fromisoformat(last_auto_date_iso)
        except (ValueError, TypeError):
            last_date = None
        if last_date is not None and (today - last_date).days < AUTO_COOLDOWN_DAYS:
            return None
        if last_auto_session_id > 0:
            newer = [s for s in analyzed if int(s.get("id") or 0) > last_auto_session_id]
            if len(newer) < MIN_SESSIONS_BETWEEN_AUTO_PROMPTS:
                return None

    case_id = str(current.get("case_id") or "")
    if case_id.strip() and any(s.get("case_id") == case_id for s in previous):
        return REASON_RETRY

    # A mode earns a proactive check only once the learner already knows the basic
    # feedback flow; the third-session guard above keeps onboarding free of this card.
    if not any(_same_mode(s, current) for s in previous):
        return REASON_NEW_MODE

    comparison = [
        s for s in previous if s.get("analysis_domain") == current.get("analysis_domain")
    ][:3]
    if len(comparison) >= 2:
        baseline = sum(_overall_score(s) for s in comparison) / len(comparison)
        if abs(_overall_score(current) - baseline) >= PERFORMANCE_SHIFT_POINTS:
            return REASON_PERFORMANCE_SHIFT
    return None


def parse_history(raw_json: str) -> list[dict[str, Any]]:
    try:
        array = json.loads(raw_json if raw_json.strip() else "[]")
    except (ValueError, TypeError):
        return []
    if not isinstance(array, list):
        return []
    out: list[dict[str, Any]] = []
    for item in array:
        if not isinstance(item, dict):
            continue
        feeling = feeling_from_wire_name(item.get("feeling"))
        if feeling is None:
            continue
        session_id = item.get("session_id")
        out.append({
            "session_id": int(session_id) if isinstance(session_id, int) and not isinstance(session_id, bool) else 0,
            "feeling": feeling,
            "date": item.get("date") if isinstance(item.get("date"), str) else "",
            "prompt_reason": item.get("prompt_reason") if isinstance(item.get("prompt_reason"), str) else "manual",
        })
    return out


def record(
    history_json: str,
    session_id: int,
    feeling: str,
    date_iso: str,
    prompt_reason: str,
) -> str:
    """Replace any prior entry for this session, keeping the last 100 records."""
    kept = [r for r in parse_history(history_json) if r["session_id"] != session_id]
    kept.append({
        "session_id": session_id,
        "feeling": feeling,
        "date": date_iso,
        "prompt_reason": prompt_reason,
    })
    return json.dumps(kept[-100:], separators=(",", ":"), ensure_ascii=False)
