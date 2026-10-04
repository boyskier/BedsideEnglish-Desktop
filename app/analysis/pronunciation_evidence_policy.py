"""When a pronunciation finding is allowed to become an SRS card — ledger LOG-33.

Port of Android ``analysis/PronunciationEvidencePolicy.kt``.

A pronunciation finding is the least reliable kind the app produces: one noisy
clip, one model, one opinion.  Promoting it to a spaced-repetition card on first
sight would fill the learner's tracker with things a better microphone would
have disagreed about.  So a finding is held as *observed* until a **different
session** produces the same evidence, and only then does it become a card.

Confirmation is target-specific — :func:`evidence_key` keys on the pattern *and*
the word.  Two unrelated words that both drew a broad ``word_stress`` label are
not independent evidence of one learner habit.
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

#: The state a finding sits in while it waits for a second session to confirm it.
#: Rows in this state are excluded from the SRS due counters.
OBSERVED_STATE = "observed"

#: Applied after lowercasing, so the class only needs the lower half. Kotlin's
#: is ASCII by construction (`[^a-z0-9']+`) — spelled the same here rather than
#: reaching for ``\w``, which would keep non-ASCII letters and mint a different
#: key from the phone's for the same word.
_NON_KEY_CHARS = re.compile(r"[^a-z0-9']+")

_MAX_TARGET_CHARS = 80


def is_pronunciation(category: str) -> bool:
    return category.strip().lower().startswith("pronunciation")


def pattern(category: str) -> str:
    """The pattern half of a ``pronunciation:word_stress`` category label."""
    if ":" not in category:
        # Kotlin's `substringAfter(':', "other")` — no delimiter means the whole
        # label is unusable, not that the label *is* the pattern.
        return "other"
    tail = category.split(":", 1)[1].strip().lower()
    return tail or "other"


def evidence_key(category: str, target: str) -> str:
    """Confirmation is target-specific, so the key carries the word itself."""
    normalized = _NON_KEY_CHARS.sub("_", target.lower()).strip("_")
    # Truncation happens *after* the trim, so a long target can legitimately
    # leave a trailing underscore in the key. Kept: the key only has to be
    # stable and equal across the two apps, not pretty.
    normalized = normalized[:_MAX_TARGET_CHARS]
    if not normalized.strip():
        normalized = "unknown_target"
    return f"pronunciation.{pattern(category)}.{normalized}"


def has_prior_session_evidence(
    category: str,
    target: str,
    current_session_id: int | None,
    items: Sequence[Mapping[str, Any]],
) -> bool:
    """True when some *earlier* session already recorded this exact evidence.

    Non-pronunciation categories return True unconditionally — this gate exists
    only for the acoustic findings, and every other kind of correction is
    promoted on sight as it always was.
    """
    if not is_pronunciation(category):
        return True
    target_key = evidence_key(category, target)
    for item in items:
        if not is_pronunciation(str(item.get("category") or "")):
            continue
        matches_key = (
            item.get("pattern_id") == target_key
            or item.get("key") == f"pron:{target_key}"
        )
        if matches_key and item.get("last_session_id") != current_session_id:
            return True
    return False
