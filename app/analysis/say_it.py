"""LOG-03 — Say It: phrase-level drilling memory, deliberately outside the SRS.

Ports of Android `analysis/SayItProgressTracker.kt` and `analysis/SayItTakeLog.kt`.

Say It teaches *fixed high-frequency chunks*; `error_items` represent *this
learner's own* corrections. Mixing them would bury the learner's real mistakes
under a stock phrasebook, so Say It keeps its own compact memory and creates no
SRS cards.

The take log is bounded on purpose. A learner drilling one phrase all week should
be able to hear "first try vs. now", not accumulate an unbounded voice archive on
disk. Both caps evict oldest-first and hand back what they dropped, so the caller
can delete those files in the same step — an entry that leaves this index must
never leave its audio behind.
"""
from __future__ import annotations

import datetime
import json
from typing import Any

PROGRESS_SETTING_KEY = "say_it_phrase_progress_v1"
TAKES_SETTING_KEY = "say_it_takes_v1"

# Clear takes in a row that finish a phrase. Public so the UI can show progress.
PASS_TO_MASTER = 2

# Enough to hear "first try vs. now" on one phrase without becoming an archive.
MAX_PER_PHRASE = 3
# Whole-feature ceiling (~2 MB of 32 kbps mono at typical phrase length).
MAX_TOTAL = 120


def phrase_id(category: str, phrase: str) -> str:
    return f"{category.strip().lower()}|{phrase.strip().lower()}"


def _opt_int(value: Any, fallback: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return fallback
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value.strip()))
        except ValueError:
            return fallback
    return fallback


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


# --- Phrase progress (SayItProgressTracker.kt) ---


def read_progress(raw_json: str) -> dict[str, dict[str, Any]]:
    try:
        root = json.loads(raw_json if raw_json.strip() else "{}")
    except (ValueError, TypeError):
        return {}
    if not isinstance(root, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, value in root.items():
        if not isinstance(value, dict):
            continue
        focus_raw = value.get("focusWords")
        focus = [
            _text(w).strip() for w in focus_raw if _text(w).strip()
        ] if isinstance(focus_raw, list) else []
        out[key] = {
            "attempts": max(0, _opt_int(value.get("attempts"))),
            "comfortablePasses": max(0, _opt_int(value.get("comfortablePasses"))),
            "consecutivePasses": max(0, _opt_int(value.get("consecutivePasses"))),
            "lastOutcome": _text(value.get("lastOutcome")),
            "focusWords": focus,
            "nextReviewDate": _text(value.get("nextReviewDate")),
            "mastered": value.get("mastered") is True,
        }
    return out


def write_progress(progress: dict[str, dict[str, Any]]) -> str:
    root = {
        key: {
            "attempts": item.get("attempts", 0),
            "comfortablePasses": item.get("comfortablePasses", 0),
            "consecutivePasses": item.get("consecutivePasses", 0),
            "lastOutcome": item.get("lastOutcome", ""),
            "focusWords": item.get("focusWords", []),
            "nextReviewDate": item.get("nextReviewDate", ""),
            "mastered": bool(item.get("mastered", False)),
        }
        for key, item in progress.items()
    }
    return json.dumps(root, separators=(",", ":"), ensure_ascii=False)


def record_attempt(
    previous: dict[str, Any] | None,
    outcome: str,
    focus_words: list[str] | None = None,
    today: datetime.date | None = None,
) -> dict[str, Any] | None:
    """Fold one graded take into the phrase's memory.

    `could_not_assess` returns the previous state untouched: a microphone or noise
    failure is the app's problem, and letting it reset a learner's streak would
    punish them for the room they are sitting in.

    One comfortable attempt returns in 3 days; two in a row completes the phrase
    and schedules an optional 14-day confidence check. Failed clarity returns on
    the next visit.
    """
    from app.analysis import intelligibility_assessment as ia

    if outcome == ia.COULD_NOT_ASSESS:
        return _normalize_progress(previous) if previous is not None else None
    today = today or datetime.date.today()
    old = previous or {
        "attempts": 0, "comfortablePasses": 0, "consecutivePasses": 0,
        "lastOutcome": "", "focusWords": [], "nextReviewDate": "", "mastered": False,
    }
    passed = outcome == ia.COMFORTABLE
    streak = old.get("consecutivePasses", 0) + 1 if passed else 0
    mastered = streak >= PASS_TO_MASTER
    days = 14 if mastered else (3 if passed else 0)
    return {
        "attempts": old.get("attempts", 0) + 1,
        "comfortablePasses": old.get("comfortablePasses", 0) + (1 if passed else 0),
        "consecutivePasses": streak,
        # Android stores the enum *name*, not the wire name.
        "lastOutcome": outcome.upper(),
        "focusWords": [] if passed else list(focus_words or [])[:3],
        "nextReviewDate": (today + datetime.timedelta(days=days)).isoformat(),
        "mastered": mastered,
    }


def priority(progress: dict[str, Any] | None, today: datetime.date | None = None) -> int:
    """Sort due/weak phrases first without hiding the full catalogue."""
    today = today or datetime.date.today()
    if progress is None or progress.get("attempts", 0) == 0:
        return 2
    if not progress.get("mastered") and progress.get("nextReviewDate", "") <= today.isoformat():
        return 0
    if not progress.get("mastered"):
        return 1
    return 3


# --- Kept recordings (SayItTakeLog.kt) ---


def _take(path: str, duration_ms: int = 0, recorded_at: int = 0, outcome: str = "") -> dict[str, Any]:
    return {
        "path": path,
        "durationMs": duration_ms,
        "recordedAt": recorded_at,
        "outcome": outcome,
    }


def _normalize_take(row: dict[str, Any]) -> dict[str, Any]:
    """Rebuild a take in this module's own field order.

    Callers hand in plain dicts from storage or from the UI, and passing those
    straight back out would let whatever shape they happened to have become the
    stored shape. Android cannot drift this way — its takes are a data class — so
    the port owns the record instead of forwarding it.
    """
    return _take(
        _text(row.get("path")),
        max(0, _opt_int(row.get("durationMs"))),
        max(0, _opt_int(row.get("recordedAt"))),
        _text(row.get("outcome")),
    )


def _normalize_progress(row: dict[str, Any]) -> dict[str, Any]:
    """Same reason as `_normalize_take`, for one phrase's progress record."""
    focus_raw = row.get("focusWords")
    return {
        "attempts": _opt_int(row.get("attempts")),
        "comfortablePasses": _opt_int(row.get("comfortablePasses")),
        "consecutivePasses": _opt_int(row.get("consecutivePasses")),
        "lastOutcome": _text(row.get("lastOutcome")),
        "focusWords": list(focus_raw) if isinstance(focus_raw, list) else [],
        "nextReviewDate": _text(row.get("nextReviewDate")),
        "mastered": row.get("mastered") is True,
    }


def read_takes(raw_json: str) -> dict[str, list[dict[str, Any]]]:
    try:
        root = json.loads(raw_json if raw_json.strip() else "{}")
    except (ValueError, TypeError):
        return {}
    if not isinstance(root, dict):
        return {}
    out: dict[str, list[dict[str, Any]]] = {}
    for key, array in root.items():
        if not isinstance(array, list):
            continue
        takes: list[dict[str, Any]] = []
        for item in array:
            if not isinstance(item, dict):
                continue
            path = _text(item.get("path")).strip()
            if not path:
                continue
            takes.append(_take(
                path,
                max(0, _opt_int(item.get("durationMs"))),
                max(0, _opt_int(item.get("recordedAt"))),
                _text(item.get("outcome")),
            ))
        if takes:
            out[key] = sorted(takes, key=lambda t: t["recordedAt"], reverse=True)
    return out


def write_takes(log: dict[str, list[dict[str, Any]]]) -> str:
    root = {key: takes for key, takes in log.items() if takes}
    return json.dumps(root, separators=(",", ":"), ensure_ascii=False)


def _normalize_log(log: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    return {key: [_normalize_take(t) for t in takes] for key, takes in log.items()}


def add_take(
    log: dict[str, list[dict[str, Any]]],
    phrase_id_value: str,
    take: dict[str, Any],
) -> dict[str, Any]:
    """Add `take` as the newest recording, applying both caps.

    Returns `{"log": ..., "evicted": [...]}` — the evicted entries are handed back
    so the caller deletes their files in the same step.
    """
    if not phrase_id_value.strip() or not _text(take.get("path")).strip():
        # Still normalised: a rejected add must return the same shape as an
        # accepted one, or the caller's stored log changes shape by accident.
        return {"log": _normalize_log(log), "evicted": []}

    incoming = _normalize_take(take)
    existing = [
        _normalize_take(t) for t in log.get(phrase_id_value, [])
        if _text(t.get("path")) != incoming["path"]
    ]
    kept = ([incoming] + existing)[:MAX_PER_PHRASE]
    evicted = list(existing[MAX_PER_PHRASE - 1:])
    next_log = {**_normalize_log(log), phrase_id_value: kept}

    # Global ceiling: the oldest recording anywhere goes first, so today's practice
    # is never the thing that gets dropped.
    total = sum(len(takes) for takes in next_log.values())
    while total > MAX_TOTAL:
        oldest_pair = None
        for key, takes in next_log.items():
            if not takes:
                continue
            candidate = min(takes, key=lambda t: t["recordedAt"])
            if oldest_pair is None or candidate["recordedAt"] < oldest_pair[1]["recordedAt"]:
                oldest_pair = (key, candidate)
        if oldest_pair is None:
            break
        evicted.append(oldest_pair[1])
        next_log = remove_take(next_log, oldest_pair[0], oldest_pair[1]["path"])
        total -= 1
    return {"log": next_log, "evicted": evicted}


def tag_latest(
    log: dict[str, list[dict[str, Any]]],
    phrase_id_value: str,
    outcome: str,
) -> dict[str, list[dict[str, Any]]]:
    """Attach an AI verdict to the newest take (no-op when nothing was kept)."""
    log = _normalize_log(log)
    takes = log.get(phrase_id_value) or []
    if not takes:
        return log
    newest = max(takes, key=lambda t: t["recordedAt"])
    updated = [
        {**t, "outcome": outcome} if t["path"] == newest["path"] else t
        for t in takes
    ]
    return {**log, phrase_id_value: updated}


def remove_take(
    log: dict[str, list[dict[str, Any]]],
    phrase_id_value: str,
    path: str,
) -> dict[str, list[dict[str, Any]]]:
    log = _normalize_log(log)
    remaining = [t for t in log.get(phrase_id_value, []) if t["path"] != path]
    if not remaining:
        return {key: value for key, value in log.items() if key != phrase_id_value}
    return {**log, phrase_id_value: remaining}
