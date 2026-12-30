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


# (module, case id) -> a vector that Kotlin HEAD legitimately no longer produces.
#
# The `current_*` vectors and the re-synced older ones were captured at Android
# a39adacf (2026-09-29). Where a later Android commit changed the behaviour on
# purpose, the desktop follows HEAD and the stale case is listed here with the
# commit and the reason, instead of either copying an obsolete answer back or
# dropping the whole vector file. `head_output_canon` is what HEAD returns for
# the recorded args; the runner compares the port against *that*. It is derived
# by reading the Kotlin source at the named commit, not captured from a JVM run —
# replace the vector (and delete the entry) the next time vectors are re-exported.
HEAD_DIVERGED_CASES: dict[tuple[str, str], dict[str, str]] = {}

_MODELS_FETCHER_REASON = (
    "Android bfbc553f (2026-10-01) replaced the Gemini preset lists in "
    "ModelsFetcher.filterAnalysisModels / filterLiveVoiceModels (3.8/3.7 Flash and "
    "3.1-pro-preview lead the analysis list; 3.8 Live leads the voice list and the "
    "retired gemini-2.0-flash-exp is gone) and tightened both filters (analysis also "
    "drops image/transcribe/omni and any gemini-2.0-* id; live also drops "
    "translate/transcribe/tts and gemini-2.0-*). Vector captured at a39adacf, before it."
)
_GEMINI_ANALYSIS_PRESETS_HEAD = (
    '"gemini-3.8-flash","gemini-3.7-flash","gemini-3.6-flash","gemini-3.5-flash",'
    '"gemini-3.1-pro-preview","gemini-2.5-pro","gemini-3.1-flash-lite",'
    '"gemini-3.5-flash-lite","gemini-2.5-flash-lite"'
)
for _case_id, _head in (
    ("analysis_gemini_presets_only", f"[{_GEMINI_ANALYSIS_PRESETS_HEAD}]"),
    ("analysis_gemini_filters_and_dedupes",
     f'[{_GEMINI_ANALYSIS_PRESETS_HEAD},"gemini-4.0-flash","gemma-3-27b"]'),
    ("analysis_gemini_case_insensitive", f'[{_GEMINI_ANALYSIS_PRESETS_HEAD},"GEMINI-X"]'),
    ("analysis_provider_padded_and_cased", f'[{_GEMINI_ANALYSIS_PRESETS_HEAD},"gemini-x"]'),
    ("live_gemini",
     '["gemini-3.8-live","gemini-3.8-live-extended-thinking","gemini-3.1-flash-live-preview",'
     '"gemini-2.5-flash-native-audio","gemini-bidi-x","gpt-realtime-2.1"]'),
):
    HEAD_DIVERGED_CASES[("models_fetcher", _case_id)] = {
        "commit": "bfbc553f",
        "reason": _MODELS_FETCHER_REASON,
        "head_output_canon": _head,
    }
del _case_id, _head


# module -> why it legitimately carries fewer than the five vectors LOG-28 asks for.
# The exporter (CurrentTrackContractTest.kt) decides how many cases a module gets;
# a short file is listed here with the reason rather than padded with invented cases.
SMALL_VECTOR_MODULES: dict[str, str] = {
    "current_nursing_progress": (
        "CurrentTrackContractTest exports exactly four progress cases (two attempts in "
        "both orders, none, one). The same functions are pinned further by "
        "tests/test_nursing_scorecard.py."
    ),
    "current_kmle_session": (
        "CurrentTrackContractTest exports exactly four compose cases (child / adult x "
        "own voice / guardian). compose_case_json and build_patient_prompt are pinned "
        "further by tests/test_kmle_cpx.py and tests/test_kmle_cpx_exam_format.py."
    ),
}


# (module, fn) -> a vector whose output Kotlin HEAD changed in *part*.
#
# `HEAD_DIVERGED_CASES` replaces a stale answer with HEAD's, which works when the
# answer is a short list someone can derive by reading the source. A composed CPX
# case plus its 5 KB patient prompt is not that: writing HEAD's whole answer down
# by hand would only copy the port's own output back into its expectation. So
# here both sides — the frozen vector and the port — go through the same `reduce`,
# which removes exactly the parts HEAD changed and nothing else. Everything that
# survives is still compared byte for byte against what Kotlin produced, and the
# parts removed are named in `reason` and covered by the ported Kotlin unit tests.
def _sorted_keys(value):
    if isinstance(value, dict):
        return {key: _sorted_keys(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_sorted_keys(item) for item in value]
    return value


# First characters of every patient-prompt line that was added, removed or
# reworded between a39adacf and HEAD. A line starting with one of these is
# dropped from both sides; every other line must still match the vector.
_KMLE_PROMPT_CHANGED_LINES = (
    "- 이름: ",                       # added 22181937: the sheet's Korean name
    "- 문 앞 기록(",                    # removed 22181937: the 2026 sheet has no complaint
    "- 학생이 받은 문제지에는",            # added 22181937
    "- 오늘 온 이유(",                  # added 22181937
    "- 목소리는 차분하고",               # added bfbc553f
    "- 이름을 물으면",                  # removed 22181937 (replaced by the name line)
    "- 사례에 외국의 제도",              # reworded 22181937: unit conversion sentence added
    "- 사례에 없는 증상이나",             # reworded 22181937 ("사례와 대본에 없는")
    "- 사례와 대본에 없는",
    "- '환자의 생각'에 진단명이",          # added 295bf2c7
    "- 증상이나 병력을 한 번에",          # removed bfbc553f
    "- 대본의 한 줄에",                 # added bfbc553f
    "- \"소변에 특이한 게 없었나요?\"",     # added bfbc553f
    "- \"또 불편한 건 없으세요?\"에도",     # added bfbc553f
    "- 누르거나 두드릴 때의 통증은",        # reworded 22181937: refers to the scripted reactions
    "- 학생이 진찰을 말로만",             # added 22181937
)

# Keys `composeCaseJson` has added to the embedded `kmle_cpx` block since capture.
_KMLE_BLOCK_KEYS_SINCE_CAPTURE = ("scope", "patient_name", "maneuvers", "sheet_results")


def _reduce_kmle_compose(output):
    reduced = _sorted_keys(output)
    block = reduced.get("case", {}).get("kmle_cpx")
    if isinstance(block, dict):
        for key in _KMLE_BLOCK_KEYS_SINCE_CAPTURE:
            block.pop(key, None)
    reduced["patientPrompt"] = "\n".join(
        line for line in str(reduced.get("patientPrompt", "")).split("\n")
        if not line.startswith(_KMLE_PROMPT_CHANGED_LINES)
    )
    return reduced


HEAD_DIVERGED_FIELDS: dict[tuple[str, str], dict] = {
    ("current_kmle_session", "composeCaseAndPatientPrompt"): {
        "commit": "22181937, 35e55aaa, 295bf2c7, bfbc553f",
        "reason": (
            "Vector captured at a39adacf, before the Korean CPX v2 work. Since then "
            "KmleCpx.composeCaseJson embeds four more keys in the kmle_cpx block (scope, "
            "patient_name, maneuvers, sheet_results — 22181937 / 35e55aaa) and "
            "KmleCpx.buildPatientPrompt changed 16 lines: the 2026 problem sheet dropped the "
            "door-card complaint so the patient is told to say it (22181937), the diagnosis-"
            "naming guard (295bf2c7), and the 2026-10-01 delivery and one-fact-per-answer rules "
            "(bfbc553f). Compared after removing those keys and those prompt lines from both "
            "sides, with object keys sorted (the vector's maps are in JVM HashMap order). "
            "Still compared exactly: doorNote, sessionTitle, every other case field including "
            "the embedded presentation and rubric, and every unchanged prompt line. The new "
            "keys and lines are pinned by tests/test_kmle_cpx.py and "
            "tests/test_kmle_cpx_exam_format.py, ported from the Kotlin tests of those commits."
        ),
        "reduce": _reduce_kmle_compose,
    },
}


def head_field_reducer(module: str, fn: str):
    """The reducer applied to both sides of a partly-superseded vector, or None."""
    entry = HEAD_DIVERGED_FIELDS.get((module, fn))
    return entry["reduce"] if entry else None


def head_divergence(module: str, case_id: str) -> dict[str, str] | None:
    """The recorded HEAD divergence for one case, or None when the vector is current."""
    return HEAD_DIVERGED_CASES.get((module, case_id))


def minimum_cases(module: str) -> int:
    """How many vectors a module must carry (five, unless it is a documented short file)."""
    return 1 if module in SMALL_VECTOR_MODULES else 5


def is_legacy(module: str, fn: str) -> bool:
    """True when the case must be skipped rather than compared.

    A routed legacy vector is still legacy — it does not describe production
    pricing — but both ports keep a shim reproducing it, so it is compared.
    """
    return (module, fn) in LEGACY_VECTORS and (module, fn) not in ROUTED_LEGACY


def reason(module: str, fn: str) -> str:
    return LEGACY_VECTORS.get((module, fn), "")
