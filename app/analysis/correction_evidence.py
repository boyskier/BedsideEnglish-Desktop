"""LOG-07 — the evidence gate between generative feedback and the learner's profile.

Port of Android `analysis/CorrectionEvidence.kt` and `analysis/CorrectionPatternId.kt`.

Two responsibilities, both deterministic:

* **Evidence** — a correction may only enter the error tracker if it is one
  reusable minimal edit *and* it appears verbatim in a learner turn. A broad
  rewrite is useful style coaching but is not evidence of one learner error.
* **Identity** — corrections are grouped by the *rule* that must transfer to new
  speech (`prepositions.with_to_to`), not by surface-string similarity. Surface
  matching stays as the fallback for legacy rows in ``error_identity``.
"""
from __future__ import annotations

import math
import re

from app.analysis.l1_stats import normalize_category

MIN_TEXT_CONFIDENCE = 0.70

_TEXT_CATEGORIES = {
    "articles", "plurals", "verb_tense", "prepositions", "word_order",
    "word_choice", "konglish", "register", "other",
}

_LEARNER_ROLES = {"doctor", "user", "learner"}


def normalize_for_evidence(value: str) -> str:
    """Lowercase, punctuation to spaces, whitespace collapsed."""
    lowered = value.lower()
    replaced = re.sub(r"[^a-z0-9']+", " ", lowered)
    return re.sub(r"\s+", " ", replaced.strip())


def is_learner_role(role: str) -> bool:
    return role.strip().lower() in _LEARNER_ROLES


def sanitize_text_category(raw: str | None) -> str | None:
    """Canonical text-error category, or None when the tag is not a text error.

    Pronunciation findings are rejected outright: they come from audio evidence
    and belong to the pronunciation ladder, not the text error tracker.
    """
    raw_key = re.sub(r"[\s\-]+", "_", (raw or "").strip().lower())
    if raw_key.startswith("pronunciation"):
        return None
    aliased = {
        "article": "articles",
        "plural": "plurals",
        "verbtense": "verb_tense",
        "tense": "verb_tense",
        "preposition": "prepositions",
        "wordorder": "word_order",
        "wordchoice": "word_choice",
        "vocabulary": "word_choice",
    }.get(raw_key, raw_key)
    normalized = normalize_category(aliased)
    if normalized is None:
        return None
    return normalized if normalized in _TEXT_CATEGORIES else None


def sanitize_feedback_type(raw: str | None) -> str:
    return "style" if (raw or "").strip().lower() == "style" else "error"


def _token_edit_distance(a: list[str], b: list[str]) -> int:
    previous = list(range(len(b) + 1))
    for i in range(len(a)):
        diagonal = previous[0]
        previous[0] = i + 1
        for j in range(len(b)):
            above = previous[j + 1]
            previous[j + 1] = min(
                previous[j + 1] + 1,
                previous[j] + 1,
                diagonal + (0 if a[i] == b[j] else 1),
            )
            diagonal = above
    return previous[len(b)]


def is_atomic_minimal_edit(original: str, corrected: str) -> bool:
    """True when the pair teaches one reusable edit rather than a rewrite."""
    before = [t for t in normalize_for_evidence(original).split(" ") if t.strip()]
    after = [t for t in normalize_for_evidence(corrected).split(" ") if t.strip()]
    if not before or not after or before == after:
        return False
    if abs(len(before) - len(after)) > 5:
        return False
    edits = _token_edit_distance(before, after)
    allowed = max(4, math.ceil(max(len(before), len(after)) * 0.5))
    return edits <= allowed


def grounded_turn_index(
    requested_turn_index: int | None,
    original: str,
    transcript: list[tuple[str, str]],
) -> int | None:
    """Index of the learner turn containing `original` verbatim, else None.

    A supplied index is authoritative and cannot silently drift to another turn —
    a wrong index is a bug worth surfacing, not one worth papering over. A missing
    index is recovered only when exactly one learner turn contains the text.
    """
    needle = normalize_for_evidence(original)
    if not needle.strip():
        return None

    def contains_at(index: int) -> bool:
        if index < 0 or index >= len(transcript):
            return False
        role, text = transcript[index]
        if not is_learner_role(role):
            return False
        haystack = normalize_for_evidence(text)
        return f" {needle} " in f" {haystack} "

    if requested_turn_index is not None:
        return requested_turn_index if contains_at(requested_turn_index) else None
    matches = [i for i in range(len(transcript)) if contains_at(i)]
    return matches[0] if len(matches) == 1 else None


# --- Stable rule identity (CorrectionPatternId.kt) ---

_SAFE_ID = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+){1,3}$")
_ARTICLES = {"a", "an", "the"}
_PREPOSITIONS = {
    "in", "on", "at", "to", "of", "for", "with", "from", "by", "about", "since",
    "during", "after", "before", "into", "over", "under", "between",
}


def _pattern_tokens(value: str) -> list[str]:
    cleaned = re.sub(r"[^a-z0-9']+", " ", value.lower()).strip()
    return [t for t in re.split(r"\s+", cleaned) if t]


def _remove_first(source: list[str], values: list[str]) -> list[str]:
    """Multiset difference: drop only the first occurrence of each value."""
    remaining = list(source)
    for value in values:
        if value in remaining:
            remaining.remove(value)
    return remaining


def sanitize_pattern_id(raw: str | None, category: str) -> str | None:
    """Accept a model-supplied id only when well-formed and in the right family."""
    value = re.sub(r"\s+", "_", (raw or "").strip().lower().replace("-", "_"))
    if not _SAFE_ID.match(value):
        return None
    canonical = normalize_category(category)
    if canonical is None:
        return None
    return value if value.split(".")[0] == canonical else None


def derive_pattern_id(
    raw: str | None,
    category: str,
    original: str,
    corrected: str,
) -> str:
    """Stable `<category>.<rule>` id, derived structurally when none was supplied."""
    sanitized = sanitize_pattern_id(raw, category)
    if sanitized is not None:
        return sanitized

    canonical = normalize_category(category) or "other"
    before = _pattern_tokens(original)
    after = _pattern_tokens(corrected)
    added = _remove_first(after, before)
    removed = _remove_first(before, after)

    if canonical == "articles":
        if any(t in ("a", "an") for t in added) and not any(t in _ARTICLES for t in removed):
            return "articles.missing_indefinite"
        if "the" in added and not any(t in _ARTICLES for t in removed):
            return "articles.missing_definite"
        if any(t in _ARTICLES for t in removed) and not any(t in _ARTICLES for t in added):
            return "articles.unnecessary"
        return "articles.choice"

    if canonical == "plurals":
        if any(a == f"{r}s" or a == f"{r}es" for r in removed for a in added):
            return "plurals.missing_plural"
        return "plurals.countability"

    if canonical == "verb_tense":
        if any(t in {"do", "does", "did", "have", "has", "had"} for t in added):
            return "verb_tense.missing_auxiliary"
        return "verb_tense.tense_aspect"

    if canonical == "prepositions":
        replacement = next((t for t in added if t in _PREPOSITIONS), None)
        removed_prep = next((t for t in removed if t in _PREPOSITIONS), None)
        if replacement is not None and removed_prep is not None:
            return f"prepositions.{removed_prep}_to_{replacement}"
        return "prepositions.selection"

    if canonical == "word_order":
        return "word_order.question_or_clause"
    if canonical == "word_choice":
        return "word_choice.collocation"
    if canonical == "konglish":
        return "konglish.contextual_lexeme"
    if canonical == "register":
        return "register.pragmatic_softening"

    surface = re.sub(r"[^a-z0-9_]+", "", "_".join(after[:4])) or "unclassified"
    return f"other.surface_{surface}"
