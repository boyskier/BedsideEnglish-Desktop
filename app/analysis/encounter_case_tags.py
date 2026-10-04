"""UI-28 — learner-owned labels for bundled Patient Encounter cases.

Port of Android `ui/EncounterCaseTags.kt`. One portable setting instead of a
DB table for cases that ship with the app — matches the Kotlin file's own
reasoning for the same choice.
"""
from __future__ import annotations

import json

FAVORITE = "favorite"
TODO = "todo"
DIFFICULT = "difficult"

_VALID_TAGS = {FAVORITE, TODO, DIFFICULT}
#: Storage order, matching Kotlin's `entries.sortedBy { it.ordinal }`.
_TAG_ORDER = [FAVORITE, TODO, DIFFICULT]

SETTING_KEY = "encounter_case_tags"


def decode(raw: str) -> dict[str, set[str]]:
    """Unknown/malformed entries are dropped, not raised — a damaged or
    forward-version value must never take Practice down with it."""
    try:
        root = json.loads(raw) if raw.strip() else {}
    except (ValueError, TypeError):
        return {}
    if not isinstance(root, dict):
        return {}
    out: dict[str, set[str]] = {}
    for case_id, values in root.items():
        if not case_id or not isinstance(values, list):
            continue
        tags = {v for v in values if v in _VALID_TAGS}
        if tags:
            out[case_id] = tags
    return out


def encode(tags_by_case: dict[str, set[str]]) -> str:
    root = {}
    for case_id in sorted(tags_by_case):
        tags = tags_by_case[case_id]
        if case_id and tags:
            root[case_id] = [tag for tag in _TAG_ORDER if tag in tags]
    return json.dumps(root, separators=(",", ":"))


def toggle(tags_by_case: dict[str, set[str]], case_id: str, tag: str) -> dict[str, set[str]]:
    """Add `tag` to `case_id`, or remove it if already present."""
    if not case_id:
        return tags_by_case
    next_tags = set(tags_by_case.get(case_id, set()))
    if tag in next_tags:
        next_tags.discard(tag)
    else:
        next_tags.add(tag)
    updated = dict(tags_by_case)
    if next_tags:
        updated[case_id] = next_tags
    else:
        updated.pop(case_id, None)
    return updated


def load() -> dict[str, set[str]]:
    from app.db import queries
    return decode(queries.get_setting(SETTING_KEY, "{}"))


def save(tags_by_case: dict[str, set[str]]) -> None:
    from app.db import queries
    queries.set_setting(SETTING_KEY, encode(tags_by_case))
