"""The encounter picker actually loads the mirrored library — ledger item CON-01.

test_case_schema.py proves the JSON is well formed. This suite proves the
desktop's own loader reaches it: a case folder that ships content but is absent
from `config.CASE_SYSTEMS` would pass every schema check and still be invisible
to the learner.
"""
import os

import config
from app.ui.encounter_tab import _load_cases, _system_display_labels

# Case folders deliberately outside the encounter picker: each has its own tab
# or its own ledger item.
NON_ENCOUNTER_FOLDERS = {
    "lounge",               # lounge_tab
    "teachback",            # teachback_tab
    "follow_up",            # LOG-10 / UI-09
    "team_communication",   # UI-10
    # Nursing track: not an encounter system. Its cases are listed by
    # app.analysis.nursing_track.load_cards() (covered in tests/test_nursing_track.py)
    # and gated by config.NURSING_TRACK_ENABLED; the picker screen sits on top of that.
    "nursing",
}


def _content_folders() -> set[str]:
    return {
        name for name in os.listdir(config.CASES_DIR)
        if name != "__pycache__"
        and os.path.isdir(os.path.join(config.CASES_DIR, name))
        and any(f.endswith(".json") for f in os.listdir(os.path.join(config.CASES_DIR, name)))
    }


def test_loads_all_cases():
    cases = _load_cases()
    total = sum(len(v) for v in cases.values())
    assert len(cases) == len(config.CASE_SYSTEMS), (
        f"{len(cases)} systems loaded, expected {len(config.CASE_SYSTEMS)}"
    )
    assert total >= 1000, f"only {total} cases reached the picker"


def test_every_shipped_folder_is_routed_somewhere():
    """No orphan folders: content that no tab can open is content nobody sees."""
    orphans = _content_folders() - set(config.CASE_SYSTEMS) - NON_ENCOUNTER_FOLDERS
    assert not orphans, (
        f"case folders reachable from no tab: {sorted(orphans)}. Add them to "
        f"config.CASE_SYSTEMS or to NON_ENCOUNTER_FOLDERS with the ledger item "
        f"that will route them."
    )


def test_every_system_has_a_display_label():
    labels = _system_display_labels()
    missing = [s for s in config.CASE_SYSTEMS if s not in labels]
    assert not missing, f"systems with no learner-facing label: {missing}"


def test_display_labels_are_unique():
    labels = _system_display_labels()
    values = [labels[s] for s in config.CASE_SYSTEMS]
    assert len(values) == len(set(values)), "two systems share a picker label"


def test_body_systems_carry_a_full_case_set():
    cases = _load_cases()
    thin = {s: len(cases.get(s, [])) for s in config.CASE_BODY_SYSTEMS
            if len(cases.get(s, [])) < 40}
    assert not thin, f"body systems with an unexpectedly thin case set: {thin}"


def test_loaded_cases_keep_their_teaching_payloads():
    """The loader must not strip fields no desktop feature reads yet (CON-02).

    `clinical_knowledge` and `teaching` are the Open Book engine's whole input
    (LOG-01). If the loader dropped them, LOG-01 would look like a content
    problem later instead of a loader problem now.
    """
    cases = _load_cases()
    with_knowledge = sum(
        1 for group in cases.values() for case in group if case.get("clinical_knowledge")
    )
    assert with_knowledge >= 1000, f"only {with_knowledge} loaded cases kept clinical_knowledge"
