"""LOG-14 — deterministic "good time to wrap up" detector for patient encounters.

Port of Android `analysis/WrapUpDetector.kt`.

This is the language-app answer to "the patient never leaves, so the learner
talks forever": instead of a hard auto-close (which would break the classic
"oh, one more thing, doctor" grab-back), the app only ever *suggests* closure.
Detection is local and deterministic - no API call - and drives a soft UI nudge
plus the in-fiction closure behaviour in the patient system prompt.

The trigger is "the interview is substantially done AND the learner is winding
down or the visit has simply run long enough", never raw context length: context
length is invisible to the learner and unrelated to how complete the encounter
is, because a chatty patient fills it at half coverage.
"""
from __future__ import annotations

from dataclasses import dataclass

#: Below this many learner turns the encounter is too young to ever suggest closing.
MIN_DOCTOR_TURNS = 6

#: Fraction of interview phases that must be complete before closure is on the table.
CORE_PHASES_FRACTION = 0.6

#: Learner turns with no new coverage that read as "they've run out of ground to cover".
STAGNATION_TURNS = 3

#: An encounter this long is a reasonable full visit even if the learner keeps finding ground.
LONG_ENCOUNTER_SECONDS = 240


@dataclass(frozen=True)
class WrapUpSignals:
    #: Learner (doctor) turns taken so far this session.
    doctor_turns: int
    #: Wall-clock seconds since the session started.
    elapsed_seconds: float
    #: Interview phases the deterministic tracker considers complete (0..phases_total).
    phases_complete: int
    #: Total interview phases the tracker knows about (5 for the standard history).
    phases_total: int
    #: Consecutive learner turns that surfaced no new checklist coverage.
    turns_since_new_coverage: int


def should_suggest_wrap_up(signals: WrapUpSignals) -> bool:
    """True once the core interview is substantially covered AND the learner is
    either winding down or the visit has run long.

    Pure and side-effect free so the rules are testable without a live session;
    :class:`WrapUpDetector` wraps it with a one-shot latch.
    """
    if signals.doctor_turns < MIN_DOCTOR_TURNS:
        return False
    core_covered = (
        signals.phases_total > 0
        and signals.phases_complete / signals.phases_total >= CORE_PHASES_FRACTION
    )
    if not core_covered:
        return False
    return (
        signals.turns_since_new_coverage >= STAGNATION_TURNS
        or signals.elapsed_seconds >= LONG_ENCOUNTER_SECONDS
    )


class WrapUpDetector:
    """One-shot latch around :func:`should_suggest_wrap_up`.

    :meth:`observe` returns True exactly once - on the first turn the encounter
    becomes wrap-up-ready - so callers raise the nudge a single time instead of
    every turn afterwards. Not thread-safe; drive it from the transcript
    callback, which the UI already serialises onto the main thread.
    """

    def __init__(self) -> None:
        self._has_fired = False

    @property
    def has_fired(self) -> bool:
        return self._has_fired

    def observe(self, signals: WrapUpSignals) -> bool:
        if self._has_fired:
            return False
        if should_suggest_wrap_up(signals):
            self._has_fired = True
            return True
        return False
