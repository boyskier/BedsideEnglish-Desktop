"""UI-26 — the race guard for a late-arriving analysis result.

Port of Android ``ui/SessionCompletionOwnership.kt``. Two pure functions, but
without them: session A is still being analyzed when the learner starts
session B, and A's late-arriving feedback pops up on top of B's live screen.
``finishing_generation`` is the session-start counter's value at the moment A
dispatched its analysis; ``current_generation`` is that counter's value right
now. They differ exactly when a newer session has since started, in which
case A's result must be discarded rather than presented.
"""
from __future__ import annotations


def still_owns_ui(finishing_generation: int, current_generation: int) -> bool:
    """False once a newer session has started since this analysis began."""
    return finishing_generation == current_generation


def should_present_feedback(has_evaluation: bool, has_active_session: bool) -> bool:
    """Only show feedback once a result exists AND nothing is running."""
    return has_evaluation and not has_active_session
