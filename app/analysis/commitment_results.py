"""LOG-25 — the anti-hallucination guard around debrief commitment verdicts.

Port of Android `analysis/CommitmentResults.kt`.

The evaluator LLM is asked to report a ``commitment_results`` array
(kept/missed/not_applicable per open commitment). Only ids that were *actually
sent to the evaluator this session* may be accepted, so a hallucinated or stale
id can never touch another commitment's streak.

Extracted from `feedback_engine._record_commitment_results` so the selection
rule is a pure function: the persistence half (`record_commitment_check`, which
normalizes the result string and updates the kept-streak/graduation) stays in
the DB layer, and the part worth pinning against Kotlin stops being unreachable
behind a database write.
"""
from __future__ import annotations

from typing import Any


def _as_int(value: Any) -> int | None:
    """Kotlin's ``(item["id"] as? Number)?.toInt()``.

    ``bool`` is rejected even though it is an ``int`` subclass in Python: a
    ``True`` id is malformed data, and letting it through would make it compare
    equal to commitment id 1.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def planned_checks(
    commitment_results: Any,
    valid_ids: set,
) -> list[tuple[int, str]]:
    """Filter a parsed ``commitment_results`` array to ``(id, raw_result)`` pairs.

    Only ids in *valid_ids* (the open commitments actually shown to the
    evaluator) survive. Order is preserved. The raw result string is passed
    through unchanged - the caller hands it to `record_commitment_check`, which
    does the normalize/validate.

    Non-numeric ids are dropped before the membership test. Without that guard a
    result object with no ``id`` at all yields ``None``, which matches a
    ``valid_ids`` set that also picked up ``None`` from a malformed open
    commitment - and the verdict lands on whichever row that resolves to.
    """
    if not isinstance(commitment_results, list):
        return []
    out: list[tuple[int, str]] = []
    for item in commitment_results:
        if not isinstance(item, dict):
            continue
        cid = _as_int(item.get("id"))
        if cid is None or cid not in valid_ids:
            continue
        result = item.get("result")
        out.append((cid, result if isinstance(result, str) else ""))
    return out


def valid_ids_of(open_commitments: list[dict]) -> set[int]:
    """The id set to pass as *valid_ids*, with unusable ids excluded."""
    ids = set()
    for commitment in open_commitments or []:
        if not isinstance(commitment, dict):
            continue
        cid = _as_int(commitment.get("id"))
        if cid is not None:
            ids.add(cid)
    return ids
