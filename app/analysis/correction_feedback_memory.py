"""LOG-07 — local active-learning memory built from the learner's own triage decisions.

Port of Android `analysis/CorrectionFeedbackMemory.kt`.

This never silently suppresses a finding. It tells the *next* evaluator which rule
families have produced false alarms for this learner, so those need stronger
evidence — which is a calibration signal, not a filter. Suppressing a genuine
meaning-changing error because the learner once disagreed would be worse than the
false alarm it avoids, and the prompt says so explicitly.

Storage is a JSON string (`{pattern_id: {decision: count}}`) so it can live in the
same single-row settings table on both platforms.
"""
from __future__ import annotations

import json
from typing import Any

from app.analysis.kotlin_text import trim_indent

_DECISIONS = {"accepted", "not_error", "stt_error", "style_only"}

_NOTE_TEMPLATE = (
    "\n"
    "            LEARNER FEEDBACK MEMORY:\n"
    "            $rows\n"
    "            Treat this only as calibration evidence. For frequently challenged patterns, require\n"
    "            especially clear verbatim evidence and prefer omission over another speculative flag.\n"
    "            Never suppress a genuine meaning-changing error solely because of past feedback.\n"
    "        "
)


def _load(existing_json: str) -> dict[str, Any]:
    try:
        root = json.loads(existing_json or "{}")
    except (ValueError, TypeError):
        return {}
    return root if isinstance(root, dict) else {}


def _count(counts: Any, key: str) -> int:
    """`JSONObject.optInt(key, 0)` then `coerceAtLeast(0)` — negatives clamp to 0."""
    if not isinstance(counts, dict):
        return 0
    value = counts.get(key, 0)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(0, int(value))


def record(existing_json: str, pattern_id: str, decision: str) -> str:
    """Add one decision. Unknown decisions and blank ids leave the store untouched."""
    pattern = pattern_id.strip()[:120]
    normalized_decision = decision.strip().lower()
    if not pattern or normalized_decision not in _DECISIONS:
        return existing_json

    root = _load(existing_json)
    counts = root.get(pattern)
    if not isinstance(counts, dict):
        counts = {}
    counts[normalized_decision] = _count(counts, normalized_decision) + 1
    root[pattern] = counts
    return json.dumps(root, separators=(",", ":"), ensure_ascii=False)


def prompt_note(existing_json: str) -> str:
    """Calibration block for the analysis prompt; empty until a pattern has 2+ decisions."""
    root = _load(existing_json)
    entries: list[tuple[str, int, int]] = []
    for pattern, counts in root.items():
        if not isinstance(counts, dict):
            continue
        accepted = _count(counts, "accepted")
        rejected = _count(counts, "not_error") + _count(counts, "stt_error")
        style = _count(counts, "style_only")
        if accepted + rejected + style >= 2:
            entries.append((pattern, accepted, rejected + style))

    # Stable sort by total decisions, descending — ties keep insertion order. Android
    # iterates a JSONObject here, whose key order is hash-derived rather than
    # insertion-ordered, so tied patterns can come out in a different order there.
    # See PARITY_LEDGER LOG-07 for why matching that was not worth reproducing.
    entries.sort(key=lambda e: e[1] + e[2], reverse=True)
    entries = entries[:8]
    if not entries:
        return ""

    rows = "\n".join(
        f"- {pattern}: learner accepted {accepted}; challenged or marked style {challenged}"
        for pattern, accepted, challenged in entries
    )
    return trim_indent(_NOTE_TEMPLATE.replace("$rows", rows))
