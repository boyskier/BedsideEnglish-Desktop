"""Case JSON conforms to the field registry — ledger item CON-02.

`app/case_schema.py` lists every key upstream may author. This suite walks the
whole mirrored library (not just the folders wired into the encounter picker)
and fails on any key the registry does not know, so a new upstream field cannot
reach the desktop unnoticed.
"""
import json
import os

import pytest

import config
from app import case_schema


def _all_case_paths() -> list[str]:
    paths = []
    for dirpath, dirs, files in os.walk(config.CASES_DIR):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        paths.extend(os.path.join(dirpath, n) for n in files if n.endswith(".json"))
    return sorted(paths)


def _load_all() -> list[tuple[str, dict]]:
    loaded = []
    for path in _all_case_paths():
        with open(path, encoding="utf-8") as handle:
            loaded.append((os.path.relpath(path, config.CASES_DIR), json.load(handle)))
    return loaded


CASES = _load_all()


def test_library_is_the_full_mirrored_catalogue():
    assert len(CASES) >= 1200, f"only {len(CASES)} cases found; run tools/sync_content.py"


def test_every_case_is_a_json_object():
    for rel, case in CASES:
        assert isinstance(case, dict), f"{rel}: expected an object"


def test_no_unregistered_fields():
    offenders = {}
    for rel, case in CASES:
        unknown = case_schema.unknown_fields(case)
        if unknown:
            offenders[rel] = unknown
    assert not offenders, (
        "Unregistered case fields found. Add them to app/case_schema.py with the "
        f"ledger item that will consume them:\n{json.dumps(offenders, indent=2)[:2000]}"
    )


def test_field_types_match_the_registry():
    offenders = {}
    for rel, case in CASES:
        problems = case_schema.type_violations(case)
        if problems:
            offenders[rel] = problems
    assert not offenders, json.dumps(offenders, indent=2)[:2000]


def test_required_fields_present():
    for rel, case in CASES:
        for field in case_schema.REQUIRED_CASE_FIELDS:
            assert case.get(field), f"{rel}: missing required field '{field}'"


def test_case_ids_are_unique_across_the_library():
    seen: dict[str, str] = {}
    collisions = []
    for rel, case in CASES:
        case_id = case["id"]
        if case_id in seen:
            collisions.append(f"{case_id}: {seen[case_id]} and {rel}")
        seen[case_id] = rel
    assert not collisions, collisions


def test_eval_template_references_resolve():
    missing = []
    for rel, case in CASES:
        template = case.get("eval_template")
        if template and not os.path.exists(os.path.join(config.EVAL_DIR, f"{template}.json")):
            missing.append(f"{rel} -> {template}.json")
    assert not missing, missing


@pytest.mark.parametrize("field", sorted(case_schema.PENDING_CASE_FIELDS))
def test_pending_fields_name_the_ledger_item_that_will_consume_them(field):
    """PENDING is a promise, not a shrug: each one must cite where it is tracked."""
    note = case_schema.FIELDS_BY_NAME[field].note
    assert note, f"{field} is PENDING with no ledger reference"
    assert any(tag in note for tag in ("CON-", "LOG-", "UI-", "INF-")), note


def test_registry_has_no_dead_entries():
    """A registered field nobody authors anymore is stale documentation."""
    authored = set()
    for _rel, case in CASES:
        authored |= set(case)
    dead = sorted(case_schema.KNOWN_CASE_FIELDS - authored)
    assert not dead, f"registered but no longer authored upstream: {dead}"
