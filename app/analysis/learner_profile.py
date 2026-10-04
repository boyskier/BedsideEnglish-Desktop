"""LOG-07 — the learner's saved corrections, distilled into a prompt-ready block.

Port of Android `analysis/LearnerProfile.kt`.

A few hundred characters at most, no matter how many sessions of history exist —
that bound is the point. Dumping raw history into the tutor's context would grow
without limit as the learner uses the app, so this reuses the same category
weighting and stubborn-item ranking the dashboard's mistake genome already shows.
The tutor is then grounded in exactly the pattern the learner sees elsewhere in the
app, not a second divergent computation.
"""
from __future__ import annotations

from typing import Any

from app.analysis.mistake_genome import build_mistake_genome

MAX_RECURRING_CORRECTIONS = 6

_EARLY_LEARNER_NOTE = (
    "LEARNER ENGLISH PROFILE: No saved corrections yet — this is an early session. "
    "Focus on encouraging fluent output and modeling natural phrasing; don't invent weaknesses."
)


def distill(
    error_items: list[dict[str, Any]],
    max_recurring: int = MAX_RECURRING_CORRECTIONS,
) -> str:
    """Build the profile block for an LLM prompt.

    With no confirmed correction history, returns an "early learner" note so the
    caller can still frame the tutor sensibly instead of asserting weak spots that
    have not been observed.
    """
    genome = build_mistake_genome(error_items)
    if genome["total_items"] == 0:
        return _EARLY_LEARNER_NOTE

    lines = ["LEARNER ENGLISH PROFILE (from their own saved corrections):"]

    top_categories = ", ".join(
        str(entry.get("label") or "") for entry in genome["top_categories"][:4]
    )
    if top_categories.strip():
        lines.append(f"- Recurring error types: {top_categories}")

    # Concrete "keeps saying X, should say Y" pairs the tutor can drill by name.
    # Stubborn items (repeated lapses / high seen count) come first; if there are
    # not enough, top up with any other still-active correction so an early learner
    # still gets specifics rather than a generic pep talk.
    candidates = list(genome["stubborn_items"]) + [
        item for item in error_items if item.get("state") != "mastered"
    ]
    recurring: list[dict[str, Any]] = []
    seen_keys: set[Any] = set()
    for item in candidates:
        key = item.get("key")
        if key in seen_keys:
            continue
        seen_keys.add(key)
        # Kotlin's isNotBlank(): whitespace-only counts as absent.
        if not str(item.get("original") or "").strip():
            continue
        if not str(item.get("corrected") or "").strip():
            continue
        recurring.append(item)
        if len(recurring) >= max_recurring:
            break

    if recurring:
        lines.append("- Corrections that keep recurring:")
        for item in recurring:
            original = str(item.get("original") or "").strip()
            corrected = str(item.get("corrected") or "").strip()
            row = f'    "{original}" → "{corrected}"'
            lapses = int(item.get("lapses") or 0)
            if lapses > 0:
                row += f"  (relapsed {lapses}×)"
            lines.append(row)

    if genome["mastered_items"] > 0:
        lines.append(
            f"- Already improving / mastered: {genome['mastered_items']} corrections "
            "— acknowledge progress, don't re-drill these."
        )

    lines.append(
        "- This session: prioritize the recurring items above. When the learner repeats one "
        "out loud, model the natural phrasing and have them say it again correctly — one fix at a time."
    )
    return "\n".join(lines).rstrip()
