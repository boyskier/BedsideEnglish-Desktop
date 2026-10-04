"""Aggregate correction categories across sessions for the L1-interference chart.

The analysis prompt asks the evaluator to tag every correction with an error
``category`` (articles, plurals, konglish, …). This module rolls those tags up
into a frequency table so the Dashboard can show where a Korean L1 speaker's
errors actually cluster. Sessions analysed before the tag existed simply have
untagged corrections, which are skipped (not lumped into "other") so the chart
reflects only real classifications.
"""
import json
from collections import Counter

# Canonical tag -> human label, in the order the analysis prompt enumerates them.
CATEGORY_LABELS = {
    "articles": "Articles (a/the)",
    "plurals": "Plural -s",
    "verb_tense": "Verb tense",
    "prepositions": "Prepositions",
    "word_order": "Word order",
    "word_choice": "Word choice",
    "konglish": "Konglish / literal translation",
    "register": "Register (jargon vs plain)",
    "pronunciation": "Pronunciation-prone wording",
    "other": "Other",
}


def normalize_category(category: str | None) -> str | None:
    """Collapse whitespace, lowercase, spaces->underscores; unknown tags -> "other".

    Public because the correction-identity layer (``korean_l1_catalog``,
    ``correction_evidence``, ``correction_pattern_id``) all canonicalize through
    this one function; Android exposes it as ``L1Stats.normalizeCategory`` for the
    same reason. ``_normalize`` stays as the private alias the existing golden
    vectors call by name.
    """
    key = " ".join((category or "").lower().split()).replace(" ", "_")
    if not key:
        return None
    return key if key in CATEGORY_LABELS else "other"


# The frozen l1_stats vectors record `fn: "_normalize"`; keep the name callable.
_normalize = normalize_category


def aggregate_categories(sessions: list[dict]) -> dict[str, int]:
    """Count tagged corrections per category, most frequent first.

    Accepts session rows as returned by ``queries.list_sessions`` (the
    ``corrections`` column is a JSON string) or already-parsed lists.
    """
    counts: Counter = Counter()
    for sess in sessions:
        raw = sess.get("corrections")
        if not raw:
            continue
        try:
            items = json.loads(raw) if isinstance(raw, str) else raw
        except (ValueError, TypeError):
            continue
        if not isinstance(items, list):
            continue
        for c in items:
            if not isinstance(c, dict):
                continue
            key = _normalize(c.get("category", ""))
            if key:
                counts[key] += 1
    return dict(counts.most_common())
