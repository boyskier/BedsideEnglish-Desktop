"""Desktop ports reproduce Kotlin's behaviour — ledger LOG-00 / LOG-28.

Each module is its own test so a drifting port fails in isolation and names
itself in the report, mirroring Android's per-module `*GoldenTest.kt`.

These vectors are Kotlin's *current* behaviour, proved by
`:app:testDebugUnitTest --tests "com.example.medvoicetrainer.golden.*"` passing
on the Android side. Where Kotlin fixed a bug the desktop still has, this suite
is what surfaces it — that is the point, not an inconvenience. A failure here
means the two apps score, match or schedule differently for the same learner.
"""
from __future__ import annotations

import pytest

from tests.golden import runner
from tests.golden.dispatch import MODULES, dispatch_for

VECTOR_MODULES = runner.available_modules()


def test_vectors_are_present():
    assert VECTOR_MODULES, (
        "no golden vectors found. Run: "
        "python tools/golden_from_kotlin/sync_vectors.py --apply"
    )


def test_every_vector_module_has_a_dispatch_target():
    unmapped = sorted(set(VECTOR_MODULES) - set(MODULES))
    assert not unmapped, f"vectors with no entry in dispatch.MODULES: {unmapped}"


def test_dispatch_map_has_no_dead_entries():
    stale = sorted(set(MODULES) - set(VECTOR_MODULES))
    assert not stale, f"dispatch.MODULES names modules with no vectors: {stale}"


@pytest.mark.parametrize("module", VECTOR_MODULES)
def test_port_matches_kotlin(module):
    runner.run(module, dispatch_for(module))


@pytest.mark.parametrize("module", VECTOR_MODULES)
def test_module_has_meaningful_coverage(module):
    """Ledger LOG-28 asks for at least 5 vectors per module.

    A module the Kotlin exporter gave fewer cases to is listed, with the reason,
    in `provenance.SMALL_VECTOR_MODULES`.
    """
    from tests.golden import provenance

    cases = runner.load_module(module)["cases"]
    minimum = provenance.minimum_cases(module)
    assert len(cases) >= minimum, f"{module}: only {len(cases)} vectors"
    assert len({c["id"] for c in cases}) == len(cases), f"{module}: duplicate case ids"
