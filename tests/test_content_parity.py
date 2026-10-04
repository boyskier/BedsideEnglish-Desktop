"""The mirror has not drifted from upstream — ledger item CON-00.

`tools/parity_check_content.py --strict` is the CONTENT layer's definition of
done. Running it as a test means drift fails CI rather than waiting for someone
to remember the script exists.

The upstream Android tree is a sibling checkout, not a dependency of the desktop
app, so these tests skip when it is absent (a fresh clone, or the public
snapshot repo) instead of failing.
"""
import os

import pytest

from tools import content_manifest as cm
from tools import parity_check_content as checker

pytestmark = pytest.mark.skipif(
    not os.path.isdir(cm.UPSTREAM_DATA),
    reason="Android upstream checkout not present beside this repo",
)


def test_mirror_matches_upstream_exactly():
    missing, differ, extra = checker.compare_trees("all")
    assert not missing, (
        f"{len(missing)} upstream file(s) never mirrored, e.g. {missing[:5]}. "
        f"Run: python tools/sync_content.py --apply"
    )
    assert not differ, (
        f"{len(differ)} mirrored file(s) drifted, e.g. {differ[:5]}. "
        f"Content is authored upstream; re-run the sync rather than editing data/."
    )
    assert not extra, (
        f"{len(extra)} file(s) exist only in the desktop mirror, e.g. {extra[:5]}. "
        f"Author them upstream, or add them to content_manifest.EXCLUDED_* if they "
        f"are runtime artefacts."
    )


def test_runtime_caches_are_never_mirrored():
    """The learner's own recordings must stay out of the sync in both directions."""
    for rel in ("audio/whatever.wav", "listening_audio_cache/x.wav", "custom/mine.json"):
        assert cm.is_excluded(rel), rel
    for rel in ("cases/cardio/cardio_001.json", "eval/history_taking.json",
                "guides/USER_GUIDE_KO.md", "survival_situations.json"):
        assert not cm.is_excluded(rel), rel


def test_every_group_selector_matches_real_content():
    """A typo in a GROUPS selector would make `--only <group>` silently vacuous."""
    upstream = cm.walk_content(cm.UPSTREAM_DATA)
    for group in cm.GROUPS:
        matched = [rel for rel in upstream if cm.in_group(rel, group)]
        assert matched, f"--only {group} selects nothing"


def test_case_schema_audit_is_clean():
    problems, _pending, scanned = checker.audit_case_schema(cm.MIRROR_DATA)
    assert scanned >= 1200, f"only {scanned} cases scanned"
    assert not problems, dict(list(problems.items())[:10])
