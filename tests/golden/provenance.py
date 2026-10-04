"""What each golden vector actually describes — ledger LOG-00.

The frozen vectors were extracted from the *desktop Python* before the Android
port, and the Kotlin `*GoldenTest.kt` files pin Kotlin to them. It is tempting to
read "Kotlin's golden suite passes" as "these vectors describe Kotlin's current
behaviour", and for most of them it does. It is not universally true, and
believing it would make the desktop copy its own obsolete self back from a file.

Auditing all 18 Kotlin dispatches turned up the exceptions below. Each names the
Kotlin dispatch that proves it, so the claim can be rechecked rather than trusted.

Re-audit when vectors are re-synced: read each
`app/src/test/java/com/example/medvoicetrainer/golden/*GoldenTest.kt` and check
whether its lambda calls the production function or something kept alive for the
vector's benefit.
"""
from __future__ import annotations

# (module, fn) -> why this vector does NOT describe Android's production behaviour.
# Cases matching these keys are reported separately and never counted as drift.
#
# An entry here is a claim about *meaning*, not about whether the case runs. When
# both apps keep a shim reproducing the frozen arithmetic, dispatch routes to it
# and the case is compared normally (see ROUTED_LEGACY); when neither does,
# comparing would mean reproducing a formula that has been replaced, so the case
# is skipped. Either way the vector is never mistaken for current pricing.
LEGACY_VECTORS: dict[tuple[str, str], str] = {
    ("cost_tracker", "compute_gemini_voice_cost"): (
        "CostTrackerGoldenTest routes this to CostTracker.computeGeminiVoiceCostPythonParity, "
        "an internal shim kept only to verify port fidelity. Its own doc comment says "
        "'Do not price anything with this' -- it bills one linear pass at the 2.x audio rate "
        "and charges nothing for text input. Both apps price with the Live context walk "
        "(estimateGeminiLiveCost / estimate_gemini_live_cost), ported in LOG-22. "
        "NO LONGER SKIPPED: the desktop now keeps the identical shim "
        "(cost_tracker.compute_gemini_voice_cost_python_parity) and dispatch routes this "
        "vector to it, exactly as the Kotlin test does -- so the vector proves port fidelity "
        "on both sides instead of being skipped on one. It still does not describe production "
        "pricing on either, which is why the entry stays here."
    ),
}

#: Legacy vectors that a shim still reproduces on both sides, so they are run
#: rather than skipped. `is_legacy` returns False for these.
ROUTED_LEGACY: frozenset[tuple[str, str]] = frozenset({
    ("cost_tracker", "compute_gemini_voice_cost"),
})


# (module, fn) -> how the Kotlin dispatch massages the recorded args before calling.
# The desktop port is compared on the same terms; noted so the equality is not
# mistaken for a stronger claim than it is.
PREPROCESSED_VECTORS: dict[tuple[str, str], str] = {
    ("l1_stats", "aggregate_categories"): (
        "L1StatsGoldenTest injects decision='accepted' into every recorded correction "
        "because the vectors predate correction triage (UI-27). Kotlin's production path "
        "excludes unreviewed rows; the desktop has no triage yet, so both sides agree "
        "today. This vector stops proving equivalence the moment UI-27 lands."
    ),
}


# Modules LOG-28 lists that will never get vectors, and why. LOG-00 requires a
# stated reason for every exclusion -- an unexplained gap is indistinguishable
# from an oversight, which is the failure this whole exercise exists to prevent.
#
# An exclusion can also stop being true. `learning_roadmap` was excluded because
# the two apps stored scores on different scales, so no recorded argument meant
# the same thing on both sides. LOG-32 aligned the scales and nobody came back
# here, leaving a module that LOG-28 names as "rewritten on the Kotlin side"
# unpinned for a reason that had already been fixed. It is pinned now, and
# pinning it immediately found a whole skill area missing from the desktop
# roadmap (see the ledger's LOG-28 audit record). Re-read these reasons when the
# thing they blame gets fixed.
NOT_GOLDEN_ELIGIBLE: dict[str, str] = {
    "analysis_engine": "orchestrates live LLM calls; nothing deterministic to freeze",
    "shadowing_engine": "network TTS synthesis",
    "telemetry": "side effects only, no return value to compare",
    "listening_queries": "SQL layer; equivalence belongs to a DB test, not a vector",
    "vocabulary_tracker": "Android's entry point needs a Context to load its asset wordlist",
    "error_dialog": (
        "stateful and Throwable-driven; the desktop and Android surfaces take different "
        "inputs, so a shared vector would compare two different functions"
    ),
    "coach": (
        "not drift: the desktop resolves i18n through t() and returns display text, while "
        "Compose returns keys for LocalTranslate to resolve. Pinning it would force one "
        "platform to adopt the other's indirection for no benefit. The one real gap found "
        "while checking -- Android's opening_scaffold_line has no desktop counterpart at "
        "all -- is a feature gap for UI-18/UI-24, not a golden vector."
    ),
}


def is_legacy(module: str, fn: str) -> bool:
    """True when the case must be skipped rather than compared.

    A routed legacy vector is still legacy — it does not describe production
    pricing — but both ports keep a shim reproducing it, so it is compared.
    """
    return (module, fn) in LEGACY_VECTORS and (module, fn) not in ROUTED_LEGACY


def reason(module: str, fn: str) -> str:
    return LEGACY_VECTORS.get((module, fn), "")
