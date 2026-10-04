"""Bounded outcome log behind the weekly pronunciation progress read — ledger LOG-33.

Port of Android ``analysis/PronunciationProgressTracker.kt``.

Deliberately not the SRS.  A pronunciation attempt is a pass/fail event with a
timestamp, and what the learner wants from it is "am I getting this pattern",
not a card schedule.  Kept as one settings blob, capped at
:data:`MAX_EVENTS` — past that the oldest events fall off rather than growing a
log nobody reads.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping

from app.analysis import pronunciation_evidence_policy as evidence_policy

MAX_EVENTS = 200

#: Kotlin truncates the recorded target with `String.take(120)`, i.e. by UTF-16
#: code unit. Python slices by code point, so an astral character would count
#: once here and twice there. Encoding first is what keeps the two logs equal.
_MAX_TARGET_UNITS = 120


def _take_utf16(text: str, units: int) -> str:
    """Kotlin's ``String.take(n)`` — n UTF-16 code units, not n code points.

    **One recorded difference.** When the cut lands between the halves of a
    surrogate pair, Kotlin keeps the orphaned half and this drops it.  That case
    is deliberately not pinned by a vector: a lone surrogate is not
    representable in JSON, so the golden file could not carry the expected value
    in the first place.  It costs one astral character off the end of a target
    that was already being truncated for display.
    """
    encoded = text.encode("utf-16-le")
    if len(encoded) <= units * 2:
        return text
    return encoded[: units * 2].decode("utf-16-le", errors="ignore")


@dataclass(frozen=True)
class PronunciationProgressSummary:
    attempts: int
    passed: int
    focus_pattern: str | None

    @property
    def pass_rate_percent(self) -> int:
        if self.attempts == 0:
            return 0
        return int((self.passed * 100.0) / self.attempts)


def _events(raw_json: str) -> list[dict[str, Any]]:
    """``JSONArray(json.ifBlank { "[]" })`` with the throw swallowed.

    Anything that is not an array of objects reads as "no history"; the log is
    advisory, and refusing to render progress because one blob is malformed
    would be worse than showing none.
    """
    try:
        parsed = json.loads(raw_json if raw_json.strip() else "[]")
    except (ValueError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    return [item for item in parsed if isinstance(item, Mapping)]


def _opt_str(obj: Mapping[str, Any], key: str) -> str:
    value = obj.get(key)
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (int, float)):
        return str(value)
    return ""


def _opt_bool(obj: Mapping[str, Any], key: str) -> bool:
    """``org.json``'s ``optBoolean``: booleans, plus the words "true"/"false"."""
    value = obj.get(key)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.lower()
        if lowered == "true":
            return True
        if lowered == "false":
            return False
    return False


def append(
    existing_json: str,
    timestamp: str,
    category: str,
    target: str,
    passed: bool,
) -> str:
    """Record one attempt, keeping only the newest :data:`MAX_EVENTS`."""
    events = _events(existing_json)
    events.append(
        {
            "timestamp": timestamp,
            "pattern": evidence_policy.pattern(category),
            "target": _take_utf16(target, _MAX_TARGET_UNITS),
            "passed": passed,
        }
    )
    kept = events[-MAX_EVENTS:] if MAX_EVENTS > 0 else []
    return json.dumps(kept, ensure_ascii=False, separators=(",", ":"))


def summarize(existing_json: str, since_timestamp: str) -> PronunciationProgressSummary:
    """Attempts, passes and the pattern failing most since *since_timestamp*.

    Timestamps are compared as plain strings, which works because they are
    written ISO-8601 and sorts the same way. An event with no timestamp reads as
    ``""`` and so falls before any real cutoff — it is skipped, not counted.
    """
    attempts = 0
    passed = 0
    failed_by_pattern: dict[str, int] = {}
    for event in _events(existing_json):
        if _opt_str(event, "timestamp") < since_timestamp:
            continue
        attempts += 1
        if _opt_bool(event, "passed"):
            passed += 1
            continue
        pattern = _opt_str(event, "pattern")
        if not pattern.strip():
            pattern = "other"
        failed_by_pattern[pattern] = failed_by_pattern.get(pattern, 0) + 1
    focus = None
    if failed_by_pattern:
        # Kotlin takes the *maximum* under `compareBy(value).thenBy(key)`, so a
        # tie on count is broken by the alphabetically **last** pattern — not
        # the first, which is what a plain `max(..., key=count)` would give.
        focus = max(failed_by_pattern.items(), key=lambda kv: (kv[1], kv[0]))[0]
    return PronunciationProgressSummary(attempts=attempts, passed=passed, focus_pattern=focus)
