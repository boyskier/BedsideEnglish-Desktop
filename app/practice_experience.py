"""Practice-experience selection (UI-15).

A pure presentation filter, not an account type: switching between the
values never deletes or filters the learner's history or SRS data (mirrors
Android's ``PracticeExperience`` enum and ``MainViewModel.practiceExperience``).

The setting is stored as a plain string in the ``settings`` key/value table so
an unset value round-trips as ``None`` (not yet chosen) rather than a made-up
default — screens that need a concrete value call :func:`effective_experience`,
which is the only place the ``ALL_FEATURES`` fallback is applied.
"""
from __future__ import annotations

from app.db.queries import get_setting, set_setting

SETTING_KEY = "practice_experience"

ALL_FEATURES = "all_features"
EVERYDAY_ENGLISH = "everyday_english"
# 한국 의사국시 CPX (한국어): the Korean-language track. Home becomes the CPX
# station picker and History its own score history; the English tools are
# hidden, not removed.
KOREAN_CPX = "korean_cpx"

EXPERIENCES = (ALL_FEATURES, EVERYDAY_ENGLISH, KOREAN_CPX)


def from_storage(value: str | None) -> str | None:
    """A stored value as one of :data:`EXPERIENCES`, or ``None``.

    Mirrors Android's ``PracticeExperience.fromStorage``: surrounding whitespace
    and letter case are forgiven, anything else is "not chosen yet".
    """
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    return normalized if normalized in EXPERIENCES else None


def get_experience() -> str | None:
    """Return the stored choice, or ``None`` if the learner hasn't chosen yet."""
    return from_storage(get_setting(SETTING_KEY, ""))


def set_experience(value: str) -> None:
    if value not in EXPERIENCES:
        raise ValueError(f"Unknown practice experience: {value!r}")
    set_setting(SETTING_KEY, value)


def effective_experience() -> str:
    """The value every branch-point should actually render for.

    Unset safely falls back to the full app (``ALL_FEATURES``) — the learner is
    never silently narrowed to Everyday English before they've made a choice.
    """
    return get_experience() or ALL_FEATURES


def is_everyday_only() -> bool:
    return effective_experience() == EVERYDAY_ENGLISH


def is_korean_cpx() -> bool:
    """True when the learner chose the Korean CPX track (the CPX screens replace Home and History)."""
    return effective_experience() == KOREAN_CPX
