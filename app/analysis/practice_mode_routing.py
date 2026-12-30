"""Which stored session ``mode`` a generic practice case runs under.

Port of Android's ``modeForGenericPracticeCase`` (``MainActivity.kt``). Android
starts most cases through one generic entry point and derives the mode from the
case itself; the desktop's tabs each set ``SessionBase.mode`` directly, so this
is here for any launcher that starts a case it did not author the mode for — a
dashboard route, a "practise again" from History, or a new track's picker.

The mode matters downstream: it is what History filters on and what keeps one
track's per-mode statistics from being diluted by another's rubric. A nursing
case must therefore be stored as ``"nursing"``, never as ``"encounter"``.
"""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

#: ``KmleCpx.SESSION_MODE`` — spelled out so this router does not depend on the
#: Korean CPX port being importable (tests/test_practice_mode_routing.py checks
#: the two stay equal).
_KMLE_SESSION_MODE = "kmle_cpx"


def _field_equals(case_json: str, key: str, expected: str) -> bool:
    """True when the JSON *text* holds ``"key": "expected"`` anywhere, ignoring case.

    A text match rather than a parsed lookup, as in Kotlin: it also finds the
    field one level down, and it tolerates a snapshot that is not valid JSON.
    """
    pattern = '"' + re.escape(key) + '"\\s*:\\s*"' + re.escape(expected) + '"'
    return re.search(pattern, case_json, re.IGNORECASE | re.ASCII) is not None


def mode_for_generic_practice_case(case_id: str, case: Mapping[str, Any] | str | None) -> str:
    """The session mode for a case, from its id and its JSON (text or dict).

    Returns one of ``"custom"``, ``"lounge"``, ``"follow_up"``,
    ``"team_communication"``, ``"nursing"``, ``"kmle_cpx"``, ``"presentation"``
    or ``"encounter"`` (the fallback). Free Talk (``lounge_free_talk``) is a
    lounge session.
    """
    if isinstance(case, Mapping):
        case_json = json.dumps(case, ensure_ascii=False)
    else:
        case_json = "" if case is None else str(case)

    normalized_id = str(case_id or "").strip().lower()
    if normalized_id == "custom_case" or normalized_id.startswith("custom_"):
        return "custom"
    if normalized_id.startswith("lounge_"):
        return "lounge"

    if _field_equals(case_json, "encounter_type", "follow_up"):
        return "follow_up"
    if _field_equals(case_json, "session_mode", "team_communication"):
        return "team_communication"
    # Nursing sessions get their own stored mode so History can filter them and
    # so the physician track's per-mode statistics are never diluted by a
    # different profession's rubric.
    if _field_equals(case_json, "session_mode", "nursing"):
        return "nursing"
    # Korean CPX: Korean-speaking patient and Korean grader, stored apart from
    # English sessions.
    if _field_equals(case_json, "session_mode", _KMLE_SESSION_MODE):
        return _KMLE_SESSION_MODE
    if (_field_equals(case_json, "system", "presentation")
            or _field_equals(case_json, "eval_template", "case_presentation")):
        return "presentation"
    if (_field_equals(case_json, "system", "lounge")
            or _field_equals(case_json, "eval_template", "lounge")):
        return "lounge"
    if _field_equals(case_json, "id", "custom_case"):
        return "custom"
    return "encounter"
