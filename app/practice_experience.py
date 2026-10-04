"""Practice-experience selection (UI-15).

A pure presentation filter, not an account type: switching between the two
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


def get_experience() -> str | None:
    """Return the stored choice, or ``None`` if the learner hasn't chosen yet."""
    value = (get_setting(SETTING_KEY, "") or "").strip()
    return value if value in (ALL_FEATURES, EVERYDAY_ENGLISH) else None


def set_experience(value: str) -> None:
    if value not in (ALL_FEATURES, EVERYDAY_ENGLISH):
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
