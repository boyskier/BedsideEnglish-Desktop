"""LOG-06 wiring — the two ends of the Redo/Transfer loop that touch a session.

:mod:`app.analysis.redo_transfer` is the pure engine: which corrections are
worth re-saying, and what situation to transfer one into. It has no idea where
corrections come from or what a verdict does afterwards. This module is those
two ends, ported from Android `ui/screens/FeedbackScreen.kt` (the `redoTargets`
derivation) and `ui/MainViewModel.kt` (`applySpokenRedoResult`).

Kept out of the Tk files for the same reason as
:mod:`app.analysis.pronunciation_session`: a panel that can only be checked by
launching the app and speaking into it is a panel nobody checks.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from app.analysis import (
    correction_triage,
    error_identity,
    pronunciation_evidence_policy,
    pronunciation_progress_tracker,
    redo_transfer,
)
from app.db import queries

#: Re-exported from correction_triage (UI-27) — kept here so existing callers
#: of ``redo_session.ACCEPTED`` / ``redo_session.decision_key`` do not need to
#: change import sites. Do not re-declare these; UI-12's own postmortem
#: (docs/parity/PARITY_LEDGER.md §5.10) is the record of what happens when a
#: shared concept gets a second, drifting implementation.
ACCEPTED = correction_triage.ACCEPTED
decision_key = correction_triage.decision_key


def redo_targets(
    analysis: Mapping[str, Any],
    decisions: Mapping[str, str] | None = None,
    max_targets: int = redo_transfer.DEFAULT_MAX_TARGETS,
) -> list[redo_transfer.RedoTarget]:
    """The corrections worth saying out loud right now, in importance order.

    Only *explicitly* `ACCEPTED` corrections are eligible (Android
    `redoTargets`: `correctionDecisions[key] == ACCEPTED`, strict equality —
    an undecided correction is excluded, not defaulted in). Before UI-27 this
    function defaulted an absent decision to accepted; now that real triage
    exists, the caller (FeedbackWindow) is expected to pass a fully
    initialized decisions map (`correction_triage.initial_decisions`), so a
    high-confidence error is still accepted by the same default it always was
    — just recorded explicitly instead of assumed.

    Returns nothing for a locked (demo) evaluation — there are no real
    corrections behind it, and offering to re-say invented ones would be a lie
    about the learner's own session.
    """
    if analysis.get("_locked") or analysis.get("evaluation_locked"):
        return []
    decisions = decisions or {}
    candidates: list[redo_transfer.RedoTarget] = []
    for correction in analysis.get("corrections") or []:
        if not isinstance(correction, Mapping):
            continue
        key = decision_key(correction)
        if decisions.get(key) != ACCEPTED:
            continue
        candidates.append(redo_transfer.RedoTarget(
            original=str(correction.get("original") or ""),
            corrected=str(correction.get("corrected") or ""),
            explanation=str(correction.get("explanation") or ""),
            category=str(correction.get("category") or ""),
        ))
    return redo_transfer.select_redo_targets(candidates, max_targets)


def apply_redo_result(
    target: redo_transfer.RedoTarget,
    passed: bool,
    counts_toward_mastery: bool = False,
    now: datetime | None = None,
) -> str | None:
    """Feed one spoken-redo verdict back into the SRS ladder.

    Port of `applySpokenRedoResult`. Returns the matched item key, or ``None``
    when the correction is not tracked — which is normal rather than an error:
    the fuzzy matcher only claims an item it is confident about, and a redo of
    something with no SRS row simply has nothing to credit.

    Best-effort by construction. A failure here must never take down the
    feedback window: the learner has already done the work, and losing the
    screen over a bookkeeping write would cost them the rest of the report.
    """
    items = _active_items()
    if not items:
        return None
    key = error_identity.best_match(
        target.corrected.strip(), target.original.strip(), target.category, items,
    )
    if not key:
        return None
    matched = next((item for item in items if item.get("key") == key), None)
    if matched is None:
        return None
    queries.update_error_item_review(
        key, passed, counts_toward_mastery=counts_toward_mastery)
    record_pronunciation_attempt(
        str(matched.get("category") or ""),
        str(matched.get("corrected") or target.corrected),
        passed,
        now=now,
    )
    return key


def record_pronunciation_attempt(
    category: str,
    target: str,
    passed: bool,
    now: datetime | None = None,
) -> None:
    """Append one attempt to the weekly pronunciation log, if it is one.

    LOG-33 ported `PronunciationProgressTracker` and left it with no producer —
    the same shape of gap this item exists to close. Android appends from inside
    `submitSrsAnswer`, so this is the call site that was missing.
    """
    if not pronunciation_evidence_policy.is_pronunciation(category):
        return
    stamp = (now or datetime.now(timezone.utc).replace(tzinfo=None))
    try:
        existing = queries.get_setting("pronunciation_practice_history", "[]")
        queries.set_setting(
            "pronunciation_practice_history",
            pronunciation_progress_tracker.append(
                existing,
                timestamp=stamp.strftime("%Y-%m-%dT%H:%M:%S"),
                category=category,
                target=target,
                passed=passed,
            ),
        )
    except Exception:
        # Progress logging is supplementary; the review itself already landed.
        pass


def transfer_prompt_for(
    item: Mapping[str, Any],
    domain: str = "clinical",
) -> redo_transfer.TransferPrompt:
    """The transfer challenge for one tracked mistake.

    ``seen_count`` is the rotation index, so the same mistake lands in a
    different situation each time it comes up for review. That is the whole
    point of the exercise — a learner who meets the correction in one fixed
    sentence has memorised a sentence, not a rule.
    """
    return redo_transfer.build_transfer_prompt(
        corrected=str(item.get("corrected") or ""),
        domain=domain,
        variant_index=int(item.get("seen_count") or 0),
        category=str(item.get("category") or ""),
        pattern_id=str(item.get("pattern_id") or ""),
    )


def _active_items() -> list[dict]:
    try:
        return queries.get_all_error_items(order_recent=False)
    except Exception:
        return []


__all__ = [
    "ACCEPTED",
    "apply_redo_result",
    "decision_key",
    "record_pronunciation_attempt",
    "redo_targets",
    "transfer_prompt_for",
]
