"""UI-27 — the correction accept/reject/predict decision engine.

Port of the triage-related pieces of Android `ui/MainViewModel.kt` (no
dedicated `.kt` file exists there either — it is scattered through the
6,859-line file, which is exactly why the 2nd reverse audit found it, see
docs/parity/PARITY_LEDGER.md §UI-27). This module holds the *decision*
mechanics; the masked "Spot the issue" rendering lives in
``app/ui/feedback_window.py``'s FIX group.

Desktop has no ViewModel/StateFlow, so where Android mutates a
`StateFlow<Map<String, CorrectionDecision>>` in place, this module is pure
functions over an explicit `decisions: dict[str, str]` that the caller
(FeedbackWindow) owns and persists.
"""
from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from app.analysis.error_identity import normalize as _norm

#: The five states a correction's triage can be in. Serialized exactly as
#: Android's `CorrectionDecision.name.lowercase()` so a DB value written by
#: either platform means the same thing.
PENDING = "pending"
ACCEPTED = "accepted"
NOT_ERROR = "not_error"
STT_ERROR = "stt_error"
STYLE_ONLY = "style_only"

_DECISIONS = {PENDING, ACCEPTED, NOT_ERROR, STT_ERROR, STYLE_ONLY}

#: Android `MainViewModel.HIGH_CONFIDENCE_CORRECTION` — the bar for automatic-save.
HIGH_CONFIDENCE_CORRECTION = 0.85


def decision_key(correction: Mapping[str, Any]) -> str:
    """Port of Android `SrsCorrection.decisionKey()` (MainViewModel.kt:6556).

    `turn_index|category|pattern_id|normalize(original)|normalize(corrected)`
    — stable across sessions so retroactive (History) triage recognizes the
    same finding a live session already decided on.
    """
    turn_index = correction.get("turn_index")
    turn_part = str(turn_index) if turn_index is not None else "-1"
    category = str(correction.get("category") or "").strip().lower()
    pattern_id = str(correction.get("pattern_id") or "").strip().lower()
    original = _norm(str(correction.get("original") or ""))
    corrected = _norm(str(correction.get("corrected") or ""))
    return "|".join([turn_part, category, pattern_id, original, corrected])


def is_bulk_acceptable_correction(correction: Mapping[str, Any]) -> bool:
    """Android `isBulkAcceptableCorrection` — real errors only, confidently flagged.

    Style suggestions always remain a judgment call; pronunciation findings are
    saved as observations elsewhere, not swept up here.
    """
    if correction.get("feedback_type") != "error":
        return False
    confidence = correction.get("confidence")
    try:
        return confidence is not None and float(confidence) >= HIGH_CONFIDENCE_CORRECTION
    except (TypeError, ValueError):
        return False


def auto_save_correction_decision(correction: Mapping[str, Any], auto_save_enabled: bool) -> str:
    """Android `autoSaveCorrectionDecision` — the decision pre-filled when a
    card first renders. On by default; the learner may still flip it."""
    if auto_save_enabled and is_bulk_acceptable_correction(correction):
        return ACCEPTED
    return PENDING


def initial_decisions(
    corrections: Sequence[Mapping[str, Any]],
    auto_save_enabled: bool,
    locked: bool,
) -> dict[str, str]:
    """Android `initializeCorrectionDecisions` — the map a feedback screen
    starts with, before the learner touches anything. Empty for a locked
    (demo) evaluation, matching Android exactly."""
    if locked:
        return {}
    return {
        decision_key(c): auto_save_correction_decision(c, auto_save_enabled)
        for c in corrections
        if isinstance(c, Mapping)
    }


def decision_of(correction: Mapping[str, Any], decisions: Mapping[str, str]) -> str:
    return decisions.get(decision_key(correction), PENDING)


def _pattern_id_of(correction: Mapping[str, Any]) -> str:
    """Android `rememberCorrectionDecision`'s pattern-id fallback: a
    pronunciation finding's evidence key, else the structurally-derived id."""
    explicit = str(correction.get("pattern_id") or "").strip()
    if explicit:
        return explicit
    category = str(correction.get("category") or "")
    from app.analysis import pronunciation_evidence_policy as pep
    if pep.is_pronunciation(category):
        return pep.evidence_key(category, str(correction.get("corrected") or ""))
    from app.analysis.correction_evidence import derive_pattern_id
    return derive_pattern_id(
        None, category,
        str(correction.get("original") or ""), str(correction.get("corrected") or ""),
    )


def remember_correction_decision(correction: Mapping[str, Any], decision: str) -> None:
    """Feeds LOG-07's false-alarm memory (non-fatal — a bookkeeping failure
    must never take the feedback window down mid-review)."""
    try:
        from app.analysis import correction_feedback_memory as cfm
        from app.db import queries
        pattern_id = _pattern_id_of(correction)
        existing = queries.get_setting("correction_feedback_memory", "{}")
        queries.set_setting("correction_feedback_memory", cfm.record(existing, pattern_id, decision))
    except Exception:
        pass


def decide_correction(
    correction: Mapping[str, Any],
    decision: str,
    decisions: Mapping[str, str],
    locked: bool,
) -> dict[str, str] | None:
    """Android `decideCorrection`. Returns the updated decisions dict, or
    `None` for a no-op (locked evaluation, or `decision == PENDING`, which is
    not a valid target — resetting uses `reset_correction_decision` instead).

    Does not touch the SRS or feedback memory — the caller does that based on
    the (previous, new) transition, exactly like Android's own call site,
    because only the caller knows the session id.
    """
    if decision == PENDING or locked:
        return None
    key = decision_key(correction)
    updated = dict(decisions)
    updated[key] = decision
    return updated


def reset_correction_decision(
    correction: Mapping[str, Any],
    decisions: Mapping[str, str],
    locked: bool,
) -> dict[str, str] | None:
    """Android `resetCorrectionDecision`. `None` when there is nothing to reset."""
    if locked:
        return None
    key = decision_key(correction)
    previous = decisions.get(key)
    if previous is None or previous == PENDING:
        return None
    updated = dict(decisions)
    updated[key] = PENDING
    return updated


def accept_all_high_confidence_corrections(
    corrections: Sequence[Mapping[str, Any]],
    decisions: Mapping[str, str],
    locked: bool,
) -> dict[str, str]:
    """Android `acceptAllHighConfidenceCorrections` — sweeps only the
    high-confidence, still-`PENDING` items. Already-decided and low-confidence
    items are left untouched."""
    if locked:
        return dict(decisions)
    updated = dict(decisions)
    for c in corrections:
        if not isinstance(c, Mapping):
            continue
        key = decision_key(c)
        if is_bulk_acceptable_correction(c) and updated.get(key, PENDING) == PENDING:
            updated[key] = ACCEPTED
    return updated


def persist_decisions_into_corrections(
    corrections: Sequence[Mapping[str, Any]],
    decisions: Mapping[str, str],
    predictions: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Android `persistCorrectionDecisions` — stamps `decision` (and, if
    present, `learner_prediction`) onto each correction, in the same shape
    the analysis pipeline already writes to `sessions.corrections`."""
    predictions = predictions or {}
    stamped = []
    for c in corrections:
        if not isinstance(c, Mapping):
            continue
        item = dict(c)
        key = decision_key(c)
        item["decision"] = decisions.get(key, PENDING)
        if key in predictions:
            item["learner_prediction"] = predictions[key]
        stamped.append(item)
    return stamped
