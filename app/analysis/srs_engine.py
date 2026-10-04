"""SRS bridge: turn analysis-result corrections into error_items state.

Two directions of signal feed the tracker:
  * ingest_corrections  — a fresh session's tagged mistakes (negative + identity)
  * update_after_review — graded results of a "My Mistakes" drill (positive)
Both are non-fatal: any DB hiccup is swallowed so the analysis flow never breaks.
"""
from importlib import import_module

from app.analysis.error_identity import normalize as _norm


def ingest_corrections(corrections: list[dict], session_id: int) -> set:
    """Upsert every tagged correction into the SRS tracker.

    Returns the set of resolved DB keys touched this session, so the caller can
    tell which tracked errors were *present* (vs. absent) this session.
    """
    keys: set = set()
    if not corrections:
        return keys
    try:
        from app.db import queries
    except Exception:
        return keys

    for c in corrections:
        if not isinstance(c, dict):
            continue
        corrected = (c.get("corrected") or "").strip()
        if not corrected:
            continue
        try:
            resolved = queries.upsert_error_item(
                key=_norm(corrected),
                category=c.get("category") or "other",
                original=(c.get("original") or "").strip(),
                corrected=corrected,
                explanation=(c.get("explanation") or "").strip(),
                session_id=session_id,
            )
            if resolved:
                keys.add(resolved)
        except Exception:
            pass
    return keys


def register_absence(present_keys: set, session_id: int) -> None:
    """Credit active errors that did NOT recur this (non-review) session."""
    try:
        from app.db import queries
        queries.register_session_presence(present_keys, session_id)
    except Exception:
        pass


def review_verdict(item: dict) -> bool:
    """Read a checklist result's pass/fail verdict.

    The analysis prompt's schema returns ``passed``; this function used to read
    only ``met``, so every graded "My Mistakes" review scored as a failure --
    resetting the learner's streak and counting a lapse even on a perfect
    review. Accept the keys the analysis actually emits, in the order Android
    settled on: ``met`` (the historical name), then ``passed``, then
    ``elicited``. Anything absent or non-boolean is False, preserving the old
    ``bool(item.get("met", False))`` behaviour for genuinely empty results.
    """
    for key in ("met", "passed", "elicited"):
        raw = item.get(key)
        if raw is None:
            continue
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str):
            # Matches Kotlin's String.toBoolean(): case-insensitive "true" only.
            return raw.lower() == "true"
        return False
    return False


def update_after_review(checklist_results: list[dict], targets: list[dict]) -> None:
    """Update SRS streaks after a My Mistakes review session.

    Each target carries the DB ``key`` it came from. A result is matched first by
    the quoted improved form inside the checklist item text
    ('used the improved form: "..."'), then by position as a fallback. If neither
    yields a verdict the item is left untouched — a parsing miss must never be
    read as a failure and reset the student's streak.
    """
    if not targets:
        return
    try:
        queries = import_module("app.db.queries")
        results = checklist_results or []
        for i, t in enumerate(targets):
            if not isinstance(t, dict):
                continue
            key = t.get("key")
            if not key:
                continue
            met = None
            if i < len(results) and isinstance(results[i], dict):
                result_item = results[i]
                text = result_item.get("item", "") or ""
                if text.count('"') >= 2:
                    inner = text.split('"')[1]
                    if _norm(inner) == _norm(t.get("corrected", "")):
                        met = review_verdict(result_item)
                elif text.strip():
                    # A blank item text carries no verdict to read; falling through
                    # here used to score it as a failure.
                    met = review_verdict(result_item)
            if met is None:
                continue  # no verdict → no-op (never penalise on a parse miss)
            queries.update_error_item_review(key, met)
    except Exception:
        pass
