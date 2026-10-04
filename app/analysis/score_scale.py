"""LOG-32 — one storage scale for practice scores, and the display conversions.

**Storage is 0-100 integers.** That is Android's analysis schema
(`EvalPromptBuilder.CLINICAL_SCHEMA`: `"grammar_score": 0 to 100 integer`) and its
self-assessment slider (`FeedbackScreen.kt`: `valueRange = 0f..100f`). The desktop
previously asked the model for `<float 0-10>` and stored that.

Both apps were internally correct, which is exactly what made this dangerous: the
same number meant different things on either side of a shared `data/eval/*.json`
rubric, and a cross-app backup (INF-04) would have shifted every score by 10x.

Android does not display one way. Three of its modules disagree, and the desktop
matches each one deliberately rather than picking a house style:

    LearningRoadmap.kt:250   weakestScore / 10.0      -> "x/10"   unconditional
    Diagnostic.kt:12         if (d > 10.0) d / 10.0   -> "x/10"   defensive
    ProgressReport.kt:153    (no conversion)          -> "x/10"   *** see below

`ProgressReport` is the odd one out and it is an Android defect: fed real 0-100
rows it renders "70.0/10". The desktop uses :func:`to_ten` there instead, which is
a knowing divergence, documented in the ledger under LOG-32. The golden vectors
are unaffected because their recorded arguments are 0-10 sample values, so the
defensive branch never fires while comparing.
"""
from __future__ import annotations

from typing import Any

#: Storage maximum. Scores are integers in [0, STORAGE_MAX].
STORAGE_MAX = 100

#: What the self-assessment slider starts at, matching Android's `?: 50f`.
SELF_ASSESSMENT_DEFAULT = 50

#: Settings key guarding the one-time x10 migration. The migration is NOT
#: idempotent - running it twice turns a 70 into a 7000 - so it is gated on this
#: rather than on "does the column look small", which would silently re-run for a
#: learner whose scores genuinely are low.
SCALE_MIGRATION_KEY = "score_scale_migrated_v2"


def _as_float(value: Any) -> float | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def to_ten(value: Any) -> float | None:
    """Render a stored score on the 0-10 scale, tolerating legacy 0-10 rows.

    Port of Kotlin `Diagnostic.kt:12`. A value above 10 can only be the 0-100
    storage scale, because 10 is the ceiling of the old one; anything at or below
    10 is either a legacy row or a genuinely low new score, and both round to the
    same place on a 0-10 readout.
    """
    number = _as_float(value)
    if number is None:
        return None
    return number / 10.0 if number > 10.0 else number


def to_ten_strict(value: Any) -> float | None:
    """Unconditional /10, for the paths where Kotlin also converts unconditionally.

    Used by the learning roadmap so its output is byte-identical to
    `LearningRoadmap.kt`, which is what makes that module golden-pinnable at all
    (it was excluded purely because of this scale split).
    """
    number = _as_float(value)
    return None if number is None else number / 10.0


def to_storage(value: Any) -> int | None:
    """Convert a 0-10 reading into the 0-100 storage scale."""
    number = _as_float(value)
    return None if number is None else int(round(number * 10))


def clamp_storage(value: Any) -> float | None:
    """Clamp into [0, STORAGE_MAX]; the model occasionally returns 105 or -3."""
    number = _as_float(value)
    if number is None:
        return None
    return max(0.0, min(float(STORAGE_MAX), number))
