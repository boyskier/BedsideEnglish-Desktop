"""Deterministic navigation for an established-patient review — ledger LOG-10b.

Port of Android's `analysis/FollowUpFlow.kt`.

Follow-up visits do not use the first-visit history phase tracker: their useful
order is authored per case and follows the previous plan, interval response,
safety review and shared plan. This engine turns those authored steps plus the
live checklist evidence into the same :class:`~app.analysis.phase_tracker.RescueHint`
shape the encounter UI already knows how to render.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping

from app.analysis.coverage_signals import CoverageSource
from app.analysis.phase_tracker import RescueHint

#: Only these two say the learner genuinely dealt with a step. A bare or negated
#: keyword match is deliberately shown as "possible" in the checklist, and it must
#: not also tell the learner the visit is complete.
_CONFIRMED_SOURCES = frozenset({CoverageSource.LEARNER_STRONG, CoverageSource.MANUAL})

_UNCERTAIN_SOURCES = frozenset({CoverageSource.LEARNER_WEAK, CoverageSource.PATIENT_VOLUNTEERED})

#: Learner turns before a complete-looking visit is allowed to offer its closing
#: nudge. Four is enough that "everything is confirmed" reflects a conversation
#: rather than a case whose steps happened to match on the opening exchange.
_WRAP_UP_MIN_LEARNER_TURNS = 4

WRAP_UP_HINT = RescueHint(
    category="Wrap up",
    question=(
        "Before we finish, could you tell me in your own words what the plan is "
        "and when you would seek help?"
    ),
    reason="continue",
    domain_key="follow_up::wrap_up",
)

_MAX_OPTIONS = 3


@dataclass(frozen=True)
class State:
    """What the follow-up navigator currently offers."""

    primary: RescueHint | None
    options: list[RescueHint]
    wrap_up_suggested: bool


@dataclass(frozen=True)
class _AuthoredHint:
    objective: str
    category: str
    question: str


def derive(
    case_json: str,
    coverage: Mapping[str, CoverageSource] | None,
    learner_turn_count: int,
) -> State:
    """Turn the case's authored steps plus live coverage into a navigation state."""
    hints = _parse_hints(case_json)
    if not hints:
        return State(primary=None, options=[], wrap_up_suggested=False)

    coverage = coverage or {}
    open_steps = [
        h for h in hints
        if coverage.get(h.objective) is None or coverage.get(h.objective) == CoverageSource.NONE
    ]
    uncertain = [h for h in hints if coverage.get(h.objective) in _UNCERTAIN_SOURCES]

    candidates: list[RescueHint] = []
    seen: set[str] = set()
    for hint, reason in (
        [(h, "continue") for h in open_steps] + [(h, "catch_up") for h in uncertain]
    ):
        if hint.objective in seen:
            continue
        seen.add(hint.objective)
        if len(candidates) >= _MAX_OPTIONS:
            break
        candidates.append(RescueHint(
            category=hint.category,
            question=hint.question,
            reason=reason,
            domain_key=f"follow_up::{hint.objective}",
        ))

    all_confirmed = all(coverage.get(h.objective) in _CONFIRMED_SOURCES for h in hints)
    wrap_ready = learner_turn_count >= _WRAP_UP_MIN_LEARNER_TURNS and all_confirmed
    options = [WRAP_UP_HINT] if wrap_ready else candidates
    return State(
        primary=options[0] if options else None,
        options=options,
        wrap_up_suggested=wrap_ready,
    )


#: practice_focus values (UI-09) — sets which chart-review path the learner
#: took before starting, and therefore whether the mid-session chart sheet
#: also shows the English-phrasing plan card.
ENGLISH_SPEAKING_FOCUS = "english_speaking"
CLINICAL_AND_ENGLISH_FOCUS = "clinical_and_english"


def with_follow_up_practice_focus(case: dict, sample_questions_opened: bool) -> dict:
    """Stamp the briefing screen's toggle choice onto the case (§핵심 판단).

    Once ``sample_questions_opened`` is True for this case attempt, the
    session is marked ``english_speaking`` even if the learner later toggles
    back to "Case notes" before pressing start — a deliberately sticky flag,
    not "whatever the toggle currently shows". The mid-session chart sheet
    reads this same field to decide whether to also render the English plan
    card, so the briefing screen's behaviour and the session's UI agree.
    """
    stamped = dict(case)
    stamped["practice_focus"] = (
        ENGLISH_SPEAKING_FOCUS if sample_questions_opened else CLINICAL_AND_ENGLISH_FOCUS
    )
    aids = dict(stamped.get("practice_aids") or {})
    aids["follow_up_english_focus"] = bool(sample_questions_opened)
    stamped["practice_aids"] = aids
    return stamped


def _parse_hints(case_json: str) -> list[_AuthoredHint]:
    """Read the case's ``follow_up_hints``, dropping any step missing a field.

    All three fields are required: an incomplete step would render as a blank
    label or an empty question box, which is worse than not offering it.
    """
    try:
        root = json.loads(case_json or "{}")
    except (ValueError, TypeError):
        return []
    if not isinstance(root, Mapping):
        return []
    entries = root.get("follow_up_hints")
    if not isinstance(entries, list):
        return []

    hints: list[_AuthoredHint] = []
    for item in entries:
        if not isinstance(item, Mapping):
            continue
        objective = _text(item.get("objective"))
        category = _text(item.get("category"))
        question = _text(item.get("question"))
        if objective and category and question:
            hints.append(_AuthoredHint(objective, category, question))
    return hints


def _text(value: Any) -> str:
    if value is None:
        return ""
    return (value if isinstance(value, str) else str(value)).strip()
