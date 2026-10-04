"""LOG-10a — follow-up visits scored against the authored task list, not the model's.

Port of Android `analysis/FollowUpEvaluation.kt`.

`learning_objectives` drives the live checklist during the visit, so it is the
canonical list here too. Model output is *evidence* for those items, never
authority to add, rename, or omit a row: a rubric the learner never saw cannot
fairly grade them, and a silently dropped objective reads as a pass.

(`FollowUpFlow.derive` — the navigation half of LOG-10 — is tracked separately as
LOG-10b. It needs `CoverageSource` / `RescueHint`, which arrive with LOG-09.)
"""
from __future__ import annotations

import json
import math
import re
from typing import Any


def is_follow_up(mode: str, case_json: str) -> bool:
    if mode == "follow_up":
        return True
    try:
        root = json.loads(case_json or "{}")
    except (ValueError, TypeError):
        return False
    return isinstance(root, dict) and root.get("encounter_type") == "follow_up"


def _checklist_key(value: str) -> str:
    """Tolerate casing and whitespace drift without fuzzy-matching a different task."""
    return re.sub(r"\s+", " ", value.strip().lower())


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _opt_bool(item: dict[str, Any], key: str, fallback: bool = False) -> bool:
    """`JSONObject.optBoolean` — true/false, and the strings "true"/"false"."""
    value = item.get(key)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        if value.lower() == "true":
            return True
        if value.lower() == "false":
            return False
    return fallback


def canonical_checklist(
    case_json: str,
    model_results: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Rebuild the model's checklist in the visit's authored order and wording.

    Unknown model rows are discarded; an omitted canonical row becomes an explicit
    failure rather than vanishing.
    """
    try:
        root = json.loads(case_json or "{}")
    except (ValueError, TypeError):
        root = {}
    raw_objectives = root.get("learning_objectives") if isinstance(root, dict) else None
    objectives = [
        _text(entry).strip()
        for entry in (raw_objectives or [])
        if _text(entry).strip()
    ] if isinstance(raw_objectives, list) else []

    # Legacy/imported follow-ups may have no authored objectives. Preserve their
    # returned checklist instead of erasing useful historical feedback.
    if not objectives:
        return _normalized_legacy_checklist(model_results)

    returned_by_name: dict[str, dict[str, Any]] = {}
    for item in model_results or []:
        if not isinstance(item, dict):
            continue
        key = _checklist_key(_text(item.get("item")))
        if key and key not in returned_by_name:
            returned_by_name[key] = item

    checklist: list[dict[str, Any]] = []
    for objective in objectives:
        returned = returned_by_name.get(_checklist_key(objective))
        if returned is None:
            passed = False
        elif "passed" in returned:
            passed = _opt_bool(returned, "passed")
        else:
            passed = _opt_bool(returned, "elicited")
        evidence = returned.get("evidence") if returned else None
        checklist.append({
            "item": objective,
            "required": True,
            "passed": passed,
            "status": "passed" if passed else "failed",
            "evidence": evidence,
        })
    return checklist


def _normalized_legacy_checklist(
    model_results: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for original in model_results or []:
        if not isinstance(original, dict):
            continue
        name = _text(original.get("item")).strip()
        if not name:
            continue
        status = _text(original.get("status")).strip()
        if not status:
            status = "passed" if _opt_bool(original, "passed", _opt_bool(original, "elicited")) else "failed"
        passed = status != "not_applicable" and _opt_bool(
            original, "passed", _opt_bool(original, "elicited")
        )
        row = dict(original)
        row["item"] = name
        row["required"] = status != "not_applicable" and _opt_bool(original, "required", True)
        row["passed"] = passed
        row["status"] = status
        result.append(row)
    return result


def completeness(checklist: list[dict[str, Any]] | None) -> float | None:
    """Required applicable tasks are the denominator.

    Optional tasks are never allowed to dilute it — padding the denominator with
    things the learner was not asked to do makes a weak visit look complete.
    """
    if checklist is None:
        return None
    applicable: list[dict[str, Any]] = []
    required: list[dict[str, Any]] = []
    for item in checklist:
        if not isinstance(item, dict):
            continue
        if _text(item.get("status")) == "not_applicable":
            continue
        applicable.append(item)
        if _opt_bool(item, "required"):
            required.append(item)
    denominator = required or applicable
    if not denominator:
        return None
    return sum(1 for item in denominator if _opt_bool(item, "passed")) / len(denominator)


def bounded_legacy_completeness(raw: Any) -> float | None:
    """Historical sessions only. Never yields an out-of-range percentage."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        number = float(raw)
    elif isinstance(raw, str):
        try:
            number = float(raw.strip())
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(number):
        return None
    scaled = number / 100.0 if number > 1.0 else number
    return min(1.0, max(0.0, scaled))
