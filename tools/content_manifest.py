"""Shared description of the mirrored content tree.

`tools/sync_content.py` (the copier) and `tools/parity_check_content.py` (the
gate) both import this module so they can never disagree about which files are
in scope. If the two had separate copies of these rules, the gate could pass on
a file the syncer silently skipped -- exactly the failure this whole exercise
exists to prevent.

Content direction, decided in `docs/parity/PARITY_LEDGER.md` (CON-01):

    Android  data/   -- upstream, single source of truth
    Desktop  data/   -- generated mirror, committed as-is, build pipeline untouched

Neither app reads the other's tree at runtime; both copy `data/` into their own
build output. The mirror is what keeps the desktop's PyInstaller bundle whole.
"""
from __future__ import annotations

import os

HERE = os.path.dirname(os.path.abspath(__file__))
DESKTOP_ROOT = os.path.dirname(HERE)
WORKSPACE = os.path.dirname(DESKTOP_ROOT)
ANDROID_ROOT = os.path.join(WORKSPACE, "Medvoicetrainer-android-app-version")

UPSTREAM_DATA = os.path.join(ANDROID_ROOT, "data")
MIRROR_DATA = os.path.join(DESKTOP_ROOT, "data")

# Runtime artefacts that live under data/ but are generated on the user's
# machine, never authored. All three are already in .gitignore.
EXCLUDED_PREFIXES = ("audio/", "listening_audio_cache/", "custom/")
EXCLUDED_DIR_NAMES = {"__pycache__", ".git"}
EXCLUDED_FILE_NAMES = {"dummy.txt", ".gitkeep", ".DS_Store", "Thumbs.db", "desktop.ini"}

# `--only <group>` selectors. Each maps to a predicate over the data-relative
# POSIX path. Groups exist so a ledger item can be verified on its own slice
# without waiting for the whole tree to be in parity.
GROUPS: dict[str, tuple[str, ...]] = {
    "cases": ("cases/",),
    "follow_up": ("cases/follow_up/", "eval/follow_up.json", "eval/foundations_followup.json"),
    "team_communication": ("cases/team_communication/", "eval/consult_referral.json",
                           "eval/transfer_handover.json"),
    "eval": ("eval/",),
    "guides": ("guides/",),
    "interview": ("interview_banks/",),
    "survival": ("survival_situations.json", "survival_personas.json", "survival_roles.json",
                 "survival_interaction_goals.json", "survival_twists.json",
                 "survival_user_states.json", "survival_transitions.json"),
    "phrases": ("foundations_phrases.json", "everyday_phrases.json"),
    "drills": ("listening_drills.json", "history_domains.json", "oet_wordlist.json"),
    "qa": ("cases_qa_progress.json", "cases_deep_medical_qa_progress.json"),
}

# `--only schema` is not a file slice; it runs the case-schema audit alone.
SCHEMA_GROUP = "schema"


def is_excluded(rel: str) -> bool:
    """True for runtime caches and OS noise that must never be mirrored."""
    if rel.startswith(EXCLUDED_PREFIXES):
        return True
    parts = rel.split("/")
    if any(part in EXCLUDED_DIR_NAMES for part in parts[:-1]):
        return True
    return parts[-1] in EXCLUDED_FILE_NAMES


def walk_content(root: str) -> set[str]:
    """Every in-scope file under a data/ tree, as data-relative POSIX paths."""
    found: set[str] = set()
    if not os.path.isdir(root):
        return found
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIR_NAMES]
        for name in files:
            rel = os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/")
            if not is_excluded(rel):
                found.add(rel)
    return found


def in_group(rel: str, group: str) -> bool:
    """Does this data-relative path belong to the named `--only` group?"""
    if group in (None, "", "all"):
        return True
    selectors = GROUPS.get(group)
    if selectors is None:
        raise KeyError(group)
    return any(rel == sel or rel.startswith(sel) for sel in selectors)


def group_names() -> list[str]:
    return sorted(GROUPS) + [SCHEMA_GROUP, "all"]
