"""Robust identity for SRS error items.

The AI re-phrases each ``corrected`` form every session, so exact string
equality silently treats "an analgesic for the pain" and "I'll give an
analgesic" as two different mistakes — and the whole re-occurrence loop leaks.

This module decides whether a freshly tagged correction is the SAME underlying
mistake as one already tracked, using a cheap, fully-local two-signal score:

  * token-set Jaccard  — robust to word re-ordering / insertions
  * SequenceMatcher    — robust to small edits / typos / morphology

We take the max of the two (each catches what the other misses), nudged by
whether the L1-interference category agrees. No embeddings, no API calls — a
full scan of the tracker (dozens–hundreds of rows) per correction is trivial.
"""
import re
from difflib import SequenceMatcher

try:
    import config
    MATCH_THRESHOLD = getattr(config, "SRS_MATCH_THRESHOLD", 0.82)
except Exception:  # pragma: no cover - config always importable in app
    MATCH_THRESHOLD = 0.82

_PUNCT = re.compile(r"[^\w\s]", flags=re.UNICODE)


def normalize(s: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    if s is None:
        return ""
    if not isinstance(s, str):
        if isinstance(s, (int, float, bool)):
            s = str(s)
        elif not s:
            return ""
        else:
            s = str(s)
    s = _PUNCT.sub(" ", s.lower())
    return " ".join(s.split())


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def similarity(a: str, b: str) -> float:
    """0..1 similarity between two correction phrases."""
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    jac = _jaccard(set(na.split()), set(nb.split()))
    seq = SequenceMatcher(None, na, nb).ratio()
    return max(jac, seq)


def best_match(
    corrected: str,
    original: str,
    category: str,
    candidates: list[dict],
    threshold: float = MATCH_THRESHOLD,
) -> str | None:
    """Return the ``key`` of the tracked item that is the same mistake, or None.

    ``candidates`` are dict rows with at least ``key``, ``corrected``,
    ``original`` and ``category``. We score on BOTH the improved form and the
    student's erroneous utterance and take the max: the AI re-phrases the
    ``corrected`` target freely, but a habitual mistake's ``original`` wording
    ("I give pain killer" → "...pain medicine") is the steadier fingerprint.
    A same-category agreement nudges the score up, a disagreement nudges it
    down, so near-threshold matches stay within their L1 category.
    """
    cat = (category or "").strip().lower()
    best_key: str | None = None
    best_score = 0.0
    for c in candidates:
        score = max(
            similarity(corrected, c.get("corrected", "")),
            similarity(original, c.get("original", "")),
        )
        c_cat = (c.get("category") or "").strip().lower()
        if cat and c_cat:
            score += 0.05 if cat == c_cat else -0.05
        if score > best_score:
            best_score = score
            best_key = c.get("key")
    return best_key if best_score >= threshold else None
