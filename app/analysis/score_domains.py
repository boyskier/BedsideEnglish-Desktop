"""Keep Survival/Lounge scores separate from clinical score semantics.

The sessions table predates Survival English and only has columns for the
clinical rubric.  New everyday dimensions therefore live in
``raw_claude_response.overall_scores``. These helpers identify everyday rows
and translate legacy Survival JSON for read-only, backwards-compatible views;
they must never translate those legacy values back into clinical aggregates.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any


SURVIVAL_METRIC_KEYS = (
    "naturalness",
    "interaction",
    "comprehension_repair",
    "fluency",
)
EVERYDAY_MODES = {"survival", "lounge"}
EVERYDAY_EVAL_NAMES = {
    "survival english eval",
    "free english lounge eval",
    "free talk eval",
}


def _value(item: Any, key: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        return item.get(key, default)
    try:
        return item[key]
    except (KeyError, TypeError, IndexError):
        return default


def is_survival_case(case_data: Mapping[str, Any] | None) -> bool:
    case_data = case_data or {}
    return bool(
        case_data.get("survival_mode")
        or case_data.get("mode") == "survival"
        or str(case_data.get("id") or "").startswith("survival_")
    )


def is_everyday_case(case_data: Mapping[str, Any] | None) -> bool:
    """Recognize non-clinical conversation cases before a DB row exists."""
    case_data = case_data or {}
    mode = str(
        case_data.get("analysis_domain")
        or case_data.get("session_mode")
        or case_data.get("mode")
        or case_data.get("system")
        or ""
    ).lower()
    return bool(
        is_survival_case(case_data)
        or mode in EVERYDAY_MODES
        or mode == "everyday"
        or str(case_data.get("id") or "").startswith("lounge_")
    )


def infer_analysis_domain(
    case_data: Mapping[str, Any] | None = None,
    eval_data: Mapping[str, Any] | None = None,
    *,
    mode: str | None = None,
    eval_template: str | None = None,
) -> str:
    """Choose the durable domain from every session-start source of truth."""
    # Korean CPX sessions are graded in Korean on medical content only. Their own
    # domain keeps them out of every English aggregate (dashboards, SRS, clinical
    # session queries).
    from app.analysis import kmle_cpx
    if str(mode or "").strip() == kmle_cpx.SESSION_MODE or (
        case_data is not None and kmle_cpx.is_kmle_case(case_data)
    ):
        return kmle_cpx.ANALYSIS_DOMAIN
    eval_data = eval_data or {}
    metric_keys = set((eval_data.get("metrics") or {}).keys())
    eval_names = {
        str(eval_template or "").strip().lower(),
        str(eval_data.get("name") or "").strip().lower(),
    }
    everyday = bool(
        str(mode or "").lower() in EVERYDAY_MODES
        or is_everyday_case(case_data)
        or metric_keys & {"naturalness", "interaction", "comprehension_repair"}
        or eval_names & EVERYDAY_EVAL_NAMES
    )
    return "everyday" if everyday else "clinical"


def is_everyday_domain(domain: str | None) -> bool:
    """Read an already-decided domain string, defaulting an absent one to clinical.

    Distinct from :func:`is_everyday_session`, which infers the domain from a
    whole row. This one only reads the durable column that
    :func:`infer_analysis_domain` wrote. Mirrors Android's
    ``EvalPromptBuilder.isEverydayDomain``.
    """
    return str(domain if domain is not None else "clinical").lower() == "everyday"


def is_survival_session(session: Any) -> bool:
    """Recognize current and legacy Survival rows without trusting one field."""
    if str(_value(session, "mode", "") or "").lower() == "survival":
        return True
    raw_case = _value(session, "raw_case_json")
    if isinstance(raw_case, str):
        try:
            raw_case = json.loads(raw_case or "{}")
        except (TypeError, ValueError):
            raw_case = {}
    return is_survival_case(raw_case if isinstance(raw_case, Mapping) else {})


def is_everyday_session(session: Any) -> bool:
    """Recognize Survival and Lounge rows without relabeling either as clinical."""
    if str(_value(session, "analysis_domain", "") or "").lower() == "everyday":
        return True
    if str(_value(session, "mode", "") or "").lower() in EVERYDAY_MODES:
        return True
    raw_case = _value(session, "raw_case_json")
    if isinstance(raw_case, str):
        try:
            raw_case = json.loads(raw_case or "{}")
        except (TypeError, ValueError):
            raw_case = {}
    return is_everyday_case(raw_case if isinstance(raw_case, Mapping) else {})


def is_kmle_session(session: Any) -> bool:
    """Recognize a Korean CPX row by its stored mode or domain (``KmleCpx.isKmleSession``)."""
    from app.analysis import kmle_cpx
    return kmle_cpx.is_kmle_session(
        _value(session, "mode"), _value(session, "analysis_domain")
    )


def clinical_sessions(sessions: list[Any] | None) -> list[Any]:
    """Return only rows that may contribute to clinical analytics."""
    return [
        row for row in (sessions or [])
        if row is not None and not is_everyday_session(row) and not is_kmle_session(row)
    ]


def normalize_survival_scores(scores: Mapping[str, Any] | None) -> dict[str, Any]:
    """Read new everyday keys, falling back to the pre-separation rubric.

    Old Survival analyses used clinical database key names with everyday labels.
    The fallback is intentionally available only for an explicitly everyday
    view; clinical dashboards must exclude the entire row instead.
    """
    scores = scores or {}
    fluency = scores.get("fluency")
    if fluency is None:
        fluency = scores.get("communication_fluency")
    naturalness = scores.get("naturalness")
    if naturalness is None:
        naturalness = scores.get("grammar")
    interaction = scores.get("interaction")
    if interaction is None:
        interaction = scores.get("medical_accuracy")
    if interaction is None:
        interaction = fluency
    repair = scores.get("comprehension_repair")
    if repair is None:
        repair = scores.get("clinical_reasoning")
    return {
        key: value
        for key, value in {
            "naturalness": naturalness,
            "interaction": interaction,
            "comprehension_repair": repair,
            "fluency": fluency,
        }.items()
        if value is not None
    }
