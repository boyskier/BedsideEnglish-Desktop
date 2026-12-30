"""Maps each golden module to the desktop port under test — ledger LOG-00.

Every vector records the Python function name the original harness called. The
desktop ports kept those names, so the default dispatch is a plain
`getattr(module, fn)(**args)`. `OVERRIDES` exists for the handful of calls whose
desktop signature is positional or otherwise does not accept the recorded
keywords; each override says why.

A function the desktop does not have raises NotImplementedError, which the
runner reports as "no desktop port yet" rather than as a behavioural mismatch —
a missing port is a LOG item, a wrong answer is a bug.
"""
from __future__ import annotations

import importlib
from typing import Any, Callable

# golden module name -> desktop module path. The name follows the Android module
# the vectors came from; the desktop port sometimes lives elsewhere (unlock_sheet's
# key handling belongs to app/api_keys.py here), which is why this is a map and
# not a naming convention.
MODULES: dict[str, str] = {
    "checkin_prompt": "app.ui.checkin_prompt",
    "srs_engine": "app.analysis.srs_engine",
    "tomorrow_toast": "app.ui.tomorrow_toast",
    "unlock_sheet": "app.api_keys",
    "prompt_builder": "app.analysis.prompt_builder",
    "review_builder": "app.analysis.review_builder",
    "progress_report": "app.analysis.progress_report",
    "listening_drill": "app.analysis.listening_drill",
    "daily_mission": "app.analysis.daily_mission",
    "teachback": "app.analysis.teachback",
    "cost_tracker": "app.analysis.cost_tracker",
    "debrief_engine": "app.analysis.debrief_engine",
    "demo_tour": "app.analysis.demo_tour",
    "diagnostic": "app.analysis.diagnostic",
    "error_identity": "app.analysis.error_identity",
    "exam_mode": "app.analysis.exam_mode",
    "feedback_engine": "app.analysis.feedback_engine",
    "fluency_metrics": "app.analysis.fluency_metrics",
    "guided_path": "app.analysis.guided_path",
    "intelligibility": "app.analysis.intelligibility",
    "interview_rules": "app.analysis.interview_rules",
    "l1_stats": "app.analysis.l1_stats",
    "milestones": "app.analysis.milestones",
    "mistake_genome": "app.analysis.mistake_genome",
    "presentation_builder": "app.analysis.presentation_builder",
    "score_domains": "app.analysis.score_domains",
    "scoring_calibration": "app.analysis.scoring_calibration",
    "survival_composer": "app.analysis.survival_composer",
    "wrap_up_detector": "app.analysis.wrap_up_detector",
    "safety_disclaimer_filter": "app.analysis.safety_disclaimer_filter",
    "transcript_import_parser": "app.analysis.transcript_import_parser",
    "commitment_results": "app.analysis.commitment_results",
    "guided_cue_engine": "app.analysis.guided_cue_engine",
    "session_recovery": "app.db.session_recovery",
    "tutor_prompt_builder": "app.analysis.tutor_prompt_builder",
    "encounter_case_search": "app.analysis.encounter_case_search",
    "korean_l1_catalog": "app.analysis.korean_l1_catalog",
    "correction_evidence": "app.analysis.correction_evidence",
    "correction_feedback_memory": "app.analysis.correction_feedback_memory",
    "learner_profile": "app.analysis.learner_profile",
    "misconception_review": "app.analysis.misconception_review",
    "session_reflection": "app.analysis.session_reflection",
    "stats_engine": "app.analysis.stats_engine",
    "intelligibility_assessment": "app.analysis.intelligibility_assessment",
    "follow_up_evaluation": "app.analysis.follow_up_evaluation",
    "say_it": "app.analysis.say_it",
    "soap_note_formatter": "app.analysis.soap_note_formatter",
    # Two vector files, one desktop module: the Subjective subsections carry
    # enough cases to be worth reading apart from the S/O/A/P label handling.
    "soap_subjective_subsections": "app.analysis.soap_note_formatter",
    "session_mapper": "app.analysis.session_mapper",
    "session_evaluation_mapper": "app.analysis.session_evaluation_mapper",
    "coverage_signals": "app.analysis.coverage_signals",
    "coverage_engine": "app.analysis.coverage_engine",
    "coverage_tracker": "app.analysis.coverage",
    "follow_up_flow": "app.analysis.follow_up_flow",
    "learner_audio_store": "app.voice.learner_audio_store",
    "audio_effects": "app.voice.audio_effects",
    "eval_prompt_builder": "app.analysis.eval_prompt_builder",
    "open_book_engine": "app.analysis.open_book_engine",
    "cost_pricing": "app.analysis.cost_tracker",
    "voice_session_core": "app.voice.session_safety",
    "pronunciation_audio_quality": "app.analysis.pronunciation_audio_quality",
    "scene_transition": "app.voice.scene_transition",
    "scene_transition_catalog": "app.analysis.scene_transition_catalog",
    "pronunciation_evidence_policy": "app.analysis.pronunciation_evidence_policy",
    "pronunciation_progress_tracker": "app.analysis.pronunciation_progress_tracker",
    "pronunciation_drill_builder": "app.analysis.pronunciation_drill_builder",
    "phrase_blanks": "app.analysis.phrase_blanks",
    "everyday_phrasebook": "app.analysis.everyday_phrasebook",
    "my_phrasebook": "app.analysis.my_phrasebook",
    "open_book": "app.analysis.open_book",
    "api_error": "app.api.errors",
    "gemini_service": "app.api.gemini_service",
    # Two vector files, one desktop module: the chain walk carries enough cases
    # to be worth reading on its own.
    "gemini_analysis_walk": "app.api.gemini_service",
    "azure_speech": "app.api.azure_speech",
    "models_fetcher": "app.api.models_fetcher",
    "claude_service": "app.api.claude_service",
    # Four vector files, one desktop module: the pronunciation lab is large
    # enough that one file per concern stays readable.
    "pronunciation_lab_text": "app.analysis.pronunciation_lab",
    "pronunciation_lab_prompts": "app.analysis.pronunciation_lab",
    "pronunciation_lab_parsing": "app.analysis.pronunciation_lab",
    "pronunciation_lab_azure": "app.analysis.pronunciation_lab",
    "speaking_judge_parsing": "app.analysis.speaking_judge",
    "speaking_judge_prompts": "app.analysis.speaking_judge",
    "redo_transfer": "app.analysis.redo_transfer",
    # capabilities.py holds the registry and the speed plan; the meter reading
    # lives in mic_level.py, so this module dispatches across both.
    "voice_capabilities": "app.voice.capabilities",
    "mock_voice_script": "app.voice.mock_client",
    "wsola": "app.voice.speed_control",
    "audio_environment": "app.voice.audio_effects",
    "gemini_live_usage": "app.voice.voice_api_usage",
    "openai_realtime_usage": "app.voice.voice_api_usage",
    "reconnect_policy": "app.voice.reconnect_policy",
    "learning_roadmap": "app.analysis.learning_roadmap",
    "phase_tracker": "app.analysis.phase_tracker",
    # `current_*` vectors come from CurrentTrackContractTest.kt (captured at
    # Android a39adacf): camelCase Kotlin function names, so every case goes
    # through an override below. Six files, three nursing modules.
    "current_nursing_track": "app.analysis.nursing_track",
    "current_nursing_content": "app.analysis.nursing_track",
    "current_nursing_signals": "app.analysis.nursing_signals",
    "current_nursing_scorecard": "app.analysis.nursing_scorecard",
    "current_nursing_verdict": "app.analysis.nursing_scorecard",
    "current_nursing_progress": "app.analysis.nursing_scorecard",
    "current_free_talk": "app.analysis.free_talk",
    "current_free_talk_guard": "app.analysis.free_talk",
    "current_track_routing": "app.analysis.score_domains",
    # Korean CPX track, same contract test. Four files, two modules.
    "current_kmle_content": "app.analysis.kmle_cpx",
    "current_kmle_patient": "app.analysis.kmle_cpx",
    "current_kmle_session": "app.analysis.kmle_cpx",
    "current_kmle_scorecard": "app.analysis.kmle_cpx_scorecard",
}


def _sorted_json(text: str) -> Any:
    """Re-parse a JSON string result into key-sorted containers.

    Applied to any port whose result is a *stored blob* rather than a value.
    Android builds those with `org.json`, whose `JSONObject` is HashMap-backed, so
    `toString()` emits keys in hash order — not insertion order, and not an order
    Python can reproduce. Sorting both sides compares the blob's content, which is
    the behaviour, and drops its key sequence, which is not. The Kotlin exporter
    applies the identical reduction.
    """
    import json

    stripped = text.strip()
    if not stripped or stripped[0] not in "[{":
        return text

    def sort_value(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: sort_value(value[key]) for key in sorted(value)}
        if isinstance(value, list):
            return [sort_value(item) for item in value]
        return value

    return sort_value(json.loads(stripped))

def _review_targets(module: Any, args: dict) -> Any:
    """Reduce review targets to the corrected form each one represents.

    The two sides carry different payloads around that string -- Kotlin's
    ReviewTarget has DB ids and timestamps, the desktop dict has `explanation`
    and `count` -- so comparing whole records would test bookkeeping rather than
    the grouping, ordering and dedup this function is responsible for. The
    Kotlin exporter reduces to the same shape.
    """
    targets = module.aggregate_corrections(**args)
    return [{"id": t.get("corrected")} for t in targets]


def _progress_report(module: Any, args: dict) -> Any:
    """Project the report onto a fixed, ordered key set.

    The desktop returns a bare 4-key dict from its no-data branch and a 12-key
    dict otherwise, while Kotlin always returns a full data class. `canon`
    preserves insertion order, so both sides must be reduced to the same ordered
    keys or every case fails on shape while agreeing on every value.
    """
    report = module.build_progress_report(**args)
    keys = ("has_data", "headline", "summary", "bullets", "session_count",
            "recent_average_score", "score_delta", "active_errors", "mastered_errors")
    defaults = {"bullets": [], "session_count": 0, "active_errors": 0, "mastered_errors": 0}
    return {k: report.get(k, defaults.get(k)) for k in keys}


def _daily_mission(module: Any, args: dict) -> Any:
    """Parse the recorded date and project onto a fixed, ordered key set.

    `today` travels through JSON as an ISO string; the desktop signature takes a
    `date`. The returned dict also varies by branch -- the warm-up mission omits
    `weakest_metric` entirely and carries a `route` the Kotlin data class models
    differently -- so both sides are reduced to the same ordered keys, as for
    progress_report.
    """
    import datetime

    call_args = dict(args)
    today = call_args.get("today")
    if isinstance(today, str):
        call_args["today"] = datetime.date.fromisoformat(today)
    mission = module.build_daily_mission(**call_args)
    keys = ("priority", "title", "reason", "cta", "duration_minutes",
            "weakest_metric", "weakest_score")
    return {k: mission.get(k) for k in keys}


def _teachback_case(module: Any, args: dict) -> Any:
    """Project the built case onto the fields the two apps genuinely share.

    The desktop case dict also carries `difficulty`, `chief_complaint`,
    `suggested_questions` and a `phrase_categories` block of teaching phrases;
    Kotlin's JSONObject builds the same content in a different order. Comparing
    the shared identity/persona/material fields is what proves the builder
    agrees.
    """
    case = module.build_teachback_case(**args)
    keys = ("id", "system", "eval_template", "learner_level", "coaching_mode",
            "patient_name", "persona_override", "kickoff_text", "lecture_material")
    return {k: case.get(k) for k in keys}


def _wrap_up(module: Any, args: dict) -> Any:
    """Pack the flat recorded signals into the dataclass the desktop takes.

    Both sides group these five numbers into one value object (Kotlin
    `WrapUpSignals`, desktop `WrapUpSignals`), but JSON has no place to put a
    type, so the vector records the fields flat.
    """
    return module.should_suggest_wrap_up(module.WrapUpSignals(**args))


def _planned_checks(module: Any, args: dict) -> Any:
    """`valid_ids` is a set on both sides; JSON can only carry it as an array.

    The pairs are also projected to dicts because Kotlin's `Pair` and Python's
    tuple canonicalise differently while meaning the same thing.
    """
    valid_ids = set(args.get("valid_ids") or [])
    pairs = module.planned_checks(args.get("commitment_results"), valid_ids)
    return [{"id": cid, "result": result} for cid, result in pairs]


def _next_cue(module: Any, args: dict) -> Any:
    """Rebuild the success-count lookup from the recorded map.

    The desktop signature takes a callable so the engine never touches storage;
    a callable cannot travel through JSON, so the vector records the counts it
    would have returned.
    """
    counts = args.get("success_counts") or {}
    cue = module.next_cue(
        args.get("case_data"),
        args.get("coverage"),
        lambda objective: counts.get(objective, 0),
    )
    if cue is None:
        return None
    return {
        "objective": cue.objective,
        "stage": cue.stage,
        "model_phrase": cue.model_phrase,
        "display_phrase": cue.display_phrase,
    }


def _is_recoverable(module: Any, args: dict) -> Any:
    """`now` travels as an ISO string; the desktop signature takes a datetime."""
    import datetime

    return module.is_recoverable(
        args.get("session"), datetime.datetime.fromisoformat(args["now"])
    )


def _encounter_score(module: Any, args: dict) -> Any:
    """Rebuild the search document from the recorded field map.

    Both sides model it as a value object; JSON can only carry the fields.
    """
    document = module.EncounterSearchDocument(**(args.get("document") or {}))
    return module.encounter_search_score(document, args.get("query", ""))


def _grounded_turn_index(module: Any, args: dict) -> Any:
    """The transcript is a list of (role, text) pairs; JSON carries them as arrays."""
    transcript = [(row[0], row[1]) for row in (args.get("transcript") or [])]
    return module.grounded_turn_index(
        args.get("requested_turn_index"), args.get("original", ""), transcript
    )


def _findings(items: list) -> list:
    """Sort the passthrough `deep_review` blob's keys before comparing.

    The finding itself is built field by field on both sides, so its key order is
    real. `deep_review` is carried through untouched from the evaluator's JSON, and
    Android's org.json round-trip re-orders it — including in the recorded `args`,
    so neither side sees the author's order. Sorting compares what the blob says.
    """
    projected = []
    for item in items:
        row = dict(item)
        deep = row.get("deep_review")
        if isinstance(deep, dict):
            row["deep_review"] = {key: deep[key] for key in sorted(deep)}
        projected.append(row)
    return projected


def _transcript_pairs(raw: Any) -> list | None:
    """`transcript: null` means "skip the quote gate"; JSON carries pairs as arrays."""
    if raw is None:
        return None
    return [(row[0], row[1]) for row in raw]


def _misconception_parse(module: Any, args: dict) -> Any:
    return _findings(module.parse(args.get("raw"), _transcript_pairs(args.get("transcript"))))


def _misconception_sanitize(module: Any, args: dict) -> Any:
    return _findings(
        module.sanitize_evaluation_array(
            args.get("raw"), _transcript_pairs(args.get("transcript"))
        )
    )


def _deep_review_prompts(module: Any, args: dict) -> Any:
    """Split the user prompt around the spliced case-knowledge block.

    `buildDeepReviewPrompts` pretty-prints a JSONObject into the middle of the
    prompt. org.json's printer emits hash-ordered keys and collapses single-entry
    objects onto one line; `json.dumps` does neither, and matching it would mean
    porting a Java pretty-printer to assert something that is not behaviour. The
    prose around the block — which is what actually steers the model — stays
    byte-exact, and the block itself is compared as parsed, sorted content.
    """
    system, user = module.build_deep_review_prompts(
        args.get("finding_json", ""), args.get("case_json", ""), args.get("native_language", "")
    )
    marker = "CASE KNOWLEDGE "
    head, _, after_marker = user.partition(marker)
    label, _, body = after_marker.partition(":\n")
    # Split at the closing sentence itself, not a newline+prose marker: the prompt is
    # trim_indent'd around an interpolated block, so the indentation surviving in
    # front of "Produce" is an artefact rather than a fixed literal.
    cut = body.rindex("Produce the focused")
    return {
        "system": system,
        "head": head,
        "label": label,
        "grounding": _sorted_json(body[:cut]),
        "tail": body[cut:],
    }


def _sanitize_deep_review(module: Any, args: dict) -> Any:
    """Sorted for the same reason: Android returns a JSONObject, not an ordered dict."""
    result = module.sanitize_deep_review(args.get("raw", ""))
    return {key: result[key] for key in sorted(result)}


def _reflection_reason(module: Any, args: dict) -> Any:
    """`today` travels as an ISO string; the desktop signature takes a date."""
    import datetime

    return module.automatic_prompt_reason(
        args.get("sessions_newest_first") or [],
        args.get("current_session_id", 0),
        args.get("last_auto_date_iso", ""),
        args.get("last_auto_session_id", 0),
        datetime.date.fromisoformat(args["today"]),
    )


def _due_str(module: Any, args: dict) -> Any:
    """`now` travels as an ISO string; the desktop signature takes a datetime."""
    import datetime

    return module.due_str(args["item"], datetime.datetime.fromisoformat(args["now"]))


def _compute_streak(module: Any, args: dict) -> Any:
    """`today` travels as an ISO string; the desktop signature takes a date."""
    import datetime

    return module.compute_streak(
        args.get("sessions") or [], datetime.date.fromisoformat(args["today"])
    )


def _lifetime_stats(module: Any, args: dict) -> Any:
    import datetime

    return module.compute_lifetime_stats(
        args.get("sessions") or [],
        args.get("mastered_count", 0),
        datetime.date.fromisoformat(args["today"]),
    )


def _window_stats(module: Any, args: dict) -> Any:
    """Drop `avg_response_gap`, which exists only on the desktop.

    The desktop records `avg_response_gap_seconds` per session and averages it into
    the confidence card; Android never captured that metric, so its ConfidenceWindow
    has no field for it. That is a desktop-only surface, not drift against Android —
    there is nothing on the other side to disagree with. Every shared metric is
    compared.
    """
    stats = module.window_stats(
        args.get("sessions") or [], args.get("from_iso", ""), args.get("to_iso", "")
    )
    return {key: value for key, value in stats.items() if key != "avg_response_gap"}


def _sorted_for_display(module: Any, args: dict) -> Any:
    """Reduce the ordering to the keys it produced.

    The rows themselves carry different payloads on the two sides; what this
    function is responsible for is the *sequence*, so that is what gets compared.
    """
    return [item.get("key") for item in module.sorted_for_display(args.get("items") or [])]


def _canonical_checklist(module: Any, args: dict) -> Any:
    """Sort each row's keys: Kotlin builds these as JSONObjects, which reorder."""
    rows = module.canonical_checklist(args.get("case_json", ""), args.get("model_results"))
    return [{key: row[key] for key in sorted(row)} for row in rows]


def _say_it_record(module: Any, args: dict) -> Any:
    """`today` travels as an ISO string; the desktop signature takes a date."""
    import datetime

    return module.record_attempt(
        args.get("previous"),
        args.get("outcome", ""),
        args.get("focus_words") or [],
        datetime.date.fromisoformat(args["today"]),
    )


def _say_it_priority(module: Any, args: dict) -> Any:
    import datetime

    return module.priority(args.get("progress"), datetime.date.fromisoformat(args["today"]))


def _say_it_add_take(module: Any, args: dict) -> Any:
    """Sort the inner log only.

    The result is a two-field value object (`log`, `evicted`) whose own field
    order is fixed on both sides; it is the phrase-keyed map *inside* it that
    Kotlin hands back through `toSortedMap()`.
    """
    update = module.add_take(
        args.get("log") or {}, args.get("phrase_id_value", ""), args.get("take") or {}
    )
    log = update["log"]
    return {
        "log": {key: log[key] for key in sorted(log)},
        "evicted": update["evicted"],
    }


def _sorted_map(fn_name: str) -> Callable[[Any, dict], Any]:
    """Dispatch a port whose result is a keyed map Kotlin exported sorted.

    Android holds these in a JSONObject or hands them back through `toSortedMap()`,
    so the *outer* key sequence is not part of what the function decides. Rows
    inside keep their order, which the ports build deterministically.
    """

    def call(module: Any, args: dict) -> Any:
        result = getattr(module, fn_name)(**args)
        return {key: result[key] for key in sorted(result)}

    return call


def _json_blob(fn_name: str) -> Callable[[Any, dict], Any]:
    """Dispatch a port that returns a stored JSON blob, compared key-sorted."""

    def call(module: Any, args: dict) -> Any:
        return _sorted_json(getattr(module, fn_name)(**args))

    return call


def _top_level_sorted(value: Any) -> Any:
    """Sort one map's own keys, leaving its values alone.

    Kotlin hands these back through `toSortedMap()`, which is shallow. Sorting
    recursively here would also reorder the rows *inside*, which the ports build
    in a deliberate order that is part of what they decide.
    """
    if not isinstance(value, dict):
        return value
    return {key: value[key] for key in sorted(value)}


def _history_corrections(module: Any, args: dict) -> Any:
    """Project each SrsCorrection onto its normalized fields.

    The value object exists on both sides but carries platform-only extras
    (Android keeps audio clip offsets); `as_dict` is the shared surface, and the
    Kotlin exporter projects onto the same keys in the same order.
    """
    return [
        {
            "correction": record["correction"].as_dict(),
            "decision": record["decision"],
            "learner_prediction": record["learner_prediction"],
        }
        for record in module.parsed_history_corrections(**args)
    ]


_FLUENCY_KEYS = (
    "user_word_count", "user_turn_count", "words_per_minute", "filler_rate",
    "talk_time_ratio", "avg_response_gap_seconds", "very_short_turn_count",
    "confidence_band",
)


def _evaluation_result(module: Any, args: dict) -> Any:
    """Reduce the rebuilt report to what the mapper itself decides.

    Four values are normalized rather than compared raw, for the reason given in
    GoldenExportTest.evaluationProjection: `follow_up_feedback_json` and
    `misconception_review_json` are *built* with org.json, whose key order is
    hash order, and `intelligibility`/`reliability_badge` come back sorted. Every
    other JSON column is a passthrough from storage, so it is compared as the raw
    string it is — malformed ones included, since preserving them is the point.

    `fluency_metrics` is projected onto the eight shared keys; the desktop dict
    also carries three backward-compat aliases (`filler_count`, `filler_density`,
    `avg_turn_length`) that Android's data class models as separate fields. Their
    values are already pinned by the fluency_metrics vectors.
    """
    result = module.to_evaluation_result(**args)
    metrics = result.get("fluency_metrics")
    # `nursing_scorecard_json` postdates these vectors (Android d900d301) and the
    # exporter's projection never included it; it is "{}" for every recorded
    # session anyway. The card itself is pinned by current_nursing_scorecard.
    result = {k: v for k, v in result.items() if k != "nursing_scorecard_json"}
    return {
        **result,
        "corrections": [c.as_dict() for c in result["corrections"]],
        "checklist_checked": [
            {"item": item, "passed": passed} for item, passed in result["checklist_checked"]
        ],
        "fluency_metrics": None if not metrics else {k: metrics.get(k) for k in _FLUENCY_KEYS},
        "intelligibility": _top_level_sorted(result.get("intelligibility")),
        "reliability_badge": _top_level_sorted(result.get("reliability_badge")),
        "follow_up_feedback_json": _sorted_json(result["follow_up_feedback_json"]),
        "misconception_review_json": _sorted_json(result["misconception_review_json"]),
    }


def _evidence_projection(evidence: Any) -> dict:
    """Both sides model a tick as a value object; JSON can only carry its fields."""
    return {
        "source": evidence.source.name,
        "turn_index": evidence.turn_index,
        "quote": evidence.quote,
        "is_met": evidence.is_met,
        "is_confident": evidence.is_confident,
    }


def _learner_source(module: Any, args: dict) -> Any:
    return module.learner_source(**args).name


def _merged_with(module: Any, args: dict) -> Any:
    """`mergedWith` is a method on the value object, not a free function."""
    def build(fields: list) -> Any:
        return module.CoverageEvidence(
            source=module.CoverageSource[fields[0]],
            turn_index=fields[1],
            quote=fields[2],
        )

    return _evidence_projection(build(args["evidence"]).merged_with(build(args["other"])))


def _rule_projection(rule: Any) -> dict:
    return {
        "objective": rule.objective,
        "domains": list(rule.domains),
        "min_domains": rule.min_domains,
        "tokens": list(rule.tokens),
        "min_tokens": rule.min_tokens,
        "authored": rule.authored,
        "propagates_manual_tick": rule.propagates_manual_tick,
    }


# --- LOG-02: the Everyday Phrasebook -----------------------------------------
#
# Every call below needs an override for one of two reasons. Either the argument
# is a *bank* — a list of parsed categories, which cannot be written into a
# vector, so the JSON it was parsed from travels instead and both sides parse it
# — or the result is a dataclass, which `canon` cannot serialize. The Kotlin
# exporter applies the identical reductions.


def _phrase_projection(phrase: Any) -> dict:
    return {
        "en": phrase.en,
        "function": phrase.function,
        "gloss": phrase.gloss,
        "register": phrase.register.key if phrase.register is not None else None,
        "why": phrase.why,
        "skeleton": phrase.skeleton,
        "keywords": list(phrase.keywords),
        "category_id": phrase.category_id,
        "category_name": phrase.category_name,
        "scene_specific": phrase.scene_specific,
        "id": phrase.id,
    }


def _category_projection(category: Any) -> dict:
    return {
        "id": category.id,
        "name": category.name,
        "goal": category.goal,
        "phrases": [_phrase_projection(p) for p in category.phrases],
    }


def _card_projection(card: Any) -> Any:
    if card is None:
        return None
    return {
        "title": card.title,
        "entries": [_phrase_projection(p) for p in card.entries],
        "scene_entries": [p.en for p in card.scene_entries],
        "function_entries": [p.en for p in card.function_entries],
        "is_empty": card.is_empty,
    }


def _phrasebook_bank(module: Any, args: dict, language: str = "en") -> Any:
    return module.parse_bank(args["bank_json"], language)


def _phrasebook_parse_bank(module: Any, args: dict) -> Any:
    bank = module.parse_bank(args["raw_json"], args["language"])
    return [_category_projection(c) for c in bank]


def _phrasebook_scene(module: Any, args: dict) -> Any:
    phrases = module.scene_expressions(args["case_json"], args["language"])
    return [_phrase_projection(p) for p in phrases]


def _phrasebook_spread(module: Any, args: dict) -> Any:
    bank = _phrasebook_bank(module, args)
    picked = module.spread_across_categories(bank, args["seed"], args["limit"])
    return [_phrase_projection(p) for p in picked]


def _phrasebook_card(module: Any, args: dict) -> Any:
    language = args["language"]
    bank = _phrasebook_bank(module, args, language)
    card = module.card_for(args["case_json"], bank, language, args["title"], args["limit"])
    return _card_projection(card)


def _phrasebook_preview(module: Any, args: dict) -> Any:
    bank = _phrasebook_bank(module, args)
    picked = module.preview(bank, args["case_json"], args["language"], args["limit"])
    return [_phrase_projection(p) for p in picked]


def _phrasebook_mark_previewed(module: Any, args: dict) -> Any:
    return _sorted_json(module.mark_previewed(args["case_json"]))


def _phrasebook_snapshot_write(module: Any, args: dict) -> Any:
    card = None
    if args["card_case_json"] is not None:
        card = module.card_for(args["card_case_json"], _phrasebook_bank(module, args))
    return _sorted_json(module.with_session_snapshot(args["case_json"], card))


def _phrasebook_usage(module: Any, args: dict) -> Any:
    return _sorted_json(module.with_session_usage(args["case_json"], args["used_english"]))


def _phrasebook_snapshot_read(module: Any, args: dict) -> Any:
    snapshot = module.session_snapshot(args["case_json"])
    if snapshot is None:
        return None
    return {
        "title": snapshot.title,
        "offered": [_phrase_projection(p) for p in snapshot.offered],
        # Sorted, not left as a set: the order a hash set iterates in is not
        # behaviour, and canon() would otherwise sort only this side.
        "used_ids": sorted(snapshot.used_ids),
        "used": list(snapshot.used),
        "unused": [p.en for p in snapshot.unused],
    }


def _phrasebook_aids(module: Any, args: dict) -> Any:
    aids = module.aids_from_case_json(args["case_json"])
    return {
        "level": aids.level,
        "previewed": aids.previewed,
        "offered": [_phrase_projection(p) for p in aids.offered],
        "used": list(aids.used),
        "any": aids.any,
        "unused": [p.en for p in aids.unused],
    }


def _phrasebook_rules(module: Any, args: dict) -> Any:
    bank = _phrasebook_bank(module, args)
    card = module.card_for(args["case_json"], bank, limit=args["limit"])
    if card is None:
        return None
    return [_rule_projection(r) for r in module.rules_for(card)]


def _phrasebook_mic(module: Any, args: dict) -> Any:
    from app.analysis.open_book import OpenBookMicPolicy

    return module.should_hold_mic(
        OpenBookMicPolicy.of(args["policy"]), module.PhrasebookLevel[args["level"]]
    )


def _phrasebook_level_of(module: Any, args: dict) -> Any:
    return module.PhrasebookLevel.of(args["step"]).name


def _phrasebook_next_level(module: Any, args: dict) -> Any:
    card = module.PhrasebookCard(title="", entries=())
    following = card.next_level(module.PhrasebookLevel[args["current"]])
    return None if following is None else following.name


def _phrasebook_register_of(module: Any, args: dict) -> Any:
    register = module.PhraseRegister.of(args["key"])
    return None if register is None else register.key


def _my_phrase_projection(phrase: Any) -> dict:
    return {
        "en": phrase.en,
        "original": phrase.original,
        "note": phrase.note,
        "source": phrase.source,
        "added_at": phrase.added_at,
    }


def _my_phrase_of(module: Any, row: dict) -> Any:
    return module.MyPhrase(
        en=row.get("en") or "",
        original=row.get("original") or "",
        note=row.get("note") or "",
        source=row.get("source") or "",
        added_at=int(row.get("added_at") or 0),
    )


def _my_phrasebook_read(module: Any, args: dict) -> Any:
    return [_my_phrase_projection(p) for p in module.read(args["raw_json"])]


def _my_phrasebook_write(module: Any, args: dict) -> Any:
    rows = [_my_phrase_of(module, r) for r in args["phrases"]]
    return _sorted_json(module.write(rows))


def _my_phrasebook_add(module: Any, args: dict) -> Any:
    kept = module.read(args["phrases_json"])
    result = module.add(kept, _my_phrase_of(module, args["phrase"]))
    return [_my_phrase_projection(p) for p in result]


def _my_phrasebook_remove(module: Any, args: dict) -> Any:
    result = module.remove(module.read(args["phrases_json"]), args["en"])
    return [_my_phrase_projection(p) for p in result]


def _my_phrasebook_contains(module: Any, args: dict) -> Any:
    return module.contains(module.read(args["phrases_json"]), args["en"])


def _my_phrasebook_as_category(module: Any, args: dict) -> Any:
    category = module.as_category(module.read(args["phrases_json"]))
    return None if category is None else _category_projection(category)


def _open_book_policy_of(module: Any, args: dict) -> Any:
    return module.OpenBookMicPolicy.of(args["key"]).key


# --- LOG-04a: the pronunciation lab's dependency-free modules -----------------


def _pron_progress_append(module: Any, args: dict) -> Any:
    return _sorted_json(module.append(**args))


def _pron_progress_summarize(module: Any, args: dict) -> Any:
    summary = module.summarize(**args)
    return {
        "attempts": summary.attempts,
        "passed": summary.passed,
        "focus_pattern": summary.focus_pattern,
        "pass_rate_percent": summary.pass_rate_percent,
    }


def _pron_minimal_pair(module: Any, args: dict) -> Any:
    pair = module.minimal_pair_of(args["contrast"])
    return None if pair is None else list(pair)


def _pron_build_drill(module: Any, args: dict) -> Any:
    return [
        {
            "label": stage.label,
            "text": stage.text,
            "instruction": stage.instruction,
            "minimal_pair": None if stage.minimal_pair is None else list(stage.minimal_pair),
        }
        for stage in module.build(**args)
    ]


def _rule_for(module: Any, args: dict) -> Any:
    return _rule_projection(module.rule_for(args["objective"], args.get("authored")))


def _rules_for(module: Any, args: dict) -> Any:
    return [_rule_projection(r) for r in module.rules_for(**args)]


def _drive_tracker(domains: list, case: Any, transcript: list, manual: dict | None) -> Any:
    """Replay a transcript through a tracker exactly as a live session does.

    Learner turns go to `update`, patient turns to `note_patient_turn`, both
    carrying their transcript index. Manual overrides are applied last, which is
    also when a learner taps a row. The Kotlin exporter drives it identically —
    the tracker is stateful, so a vector has to record the *sequence* that
    produced the state, not a single call.
    """
    from app.analysis.coverage import CoverageTracker

    tracker = CoverageTracker(list(domains or []), case)
    for index, (role, text) in enumerate(transcript or []):
        if role == "doctor":
            tracker.update(text, index)
        else:
            tracker.note_patient_turn(text, index)
    for key, value in (manual or {}).items():
        tracker.set_manual_override(key, value)
    return tracker


def _hint_projection(hint: Any) -> Any:
    """Reduce a hint to what it decides.

    Android returns a `CoverageHint` value object; the desktop returns the domain
    dict with `_hint_reason`/`_hint_phase` merged in, a shape its own callers
    (phase_tracker, encounter_tab) already read. Introducing the value object here
    would be a rename, not a parity fix.
    """
    if hint is None:
        return None
    return {
        "domain": hint.get("key", ""),
        "reason": hint.get("_hint_reason"),
        "phase": hint.get("_hint_phase"),
        "questions": hint.get("questions") or [],
    }


def _coverage_evaluate(module: Any, args: dict) -> Any:
    """Build the tracker the engine reads, then evaluate the case's rules against it."""
    tracker = _drive_tracker(args["domains"], args.get("case"), args["transcript"], None)
    rules = module.rules_for(args["case_json"], args["objectives"])
    evaluated = module.evaluate(rules, tracker if args["domains"] else None, args["transcript"])
    return {objective: _evidence_projection(e) for objective, e in evaluated.items()}


def _coverage_replay(module: Any, args: dict) -> Any:
    tracker = _drive_tracker(
        args["domains"], args.get("case"), args["transcript"], args.get("manual_overrides")
    )
    options = [_hint_projection(h) for h in tracker.hint_options()]
    hints = [_hint_projection(tracker.next_hint()) for _ in range(args.get("hint_calls", 0))]
    keys = sorted(d.get("key", "") for d in args["domains"])
    return {
        "covered": sorted(tracker.covered),
        "volunteered": sorted(tracker.volunteered),
        "resolved": sorted(tracker.resolved),
        "furthest_phase": tracker.furthest_phase,
        "last_phase": tracker.last_phase,
        "learner_turns": tracker.learner_turns,
        "evidence": {key: _evidence_projection(tracker.evidence_for(key)) for key in keys},
        "hint_options": options,
        "next_hints": hints,
    }


def _coverage_phase_items(module: Any, args: dict) -> Any:
    tracker = _drive_tracker(args["domains"], args.get("case"), args["transcript"], None)
    return sorted(tracker.phase_items(args["phase"], resolved_only=args["resolved_only"]))


def _follow_up_derive(module: Any, args: dict) -> Any:
    """Rebuild the coverage enum from its recorded names; project the state.

    Both sides model the result as a value object holding value objects, and JSON
    can only carry the fields.
    """
    from app.analysis.coverage_signals import CoverageSource

    def rescue(hint: Any) -> Any:
        if hint is None:
            return None
        return {
            "category": hint.category,
            "question": hint.question,
            "reason": hint.reason,
            "domain_key": hint.domain_key,
        }

    state = module.derive(
        args["case_json"],
        {key: CoverageSource[value] for key, value in (args.get("coverage") or {}).items()},
        args["learner_turn_count"],
    )
    return {
        "primary": rescue(state.primary),
        "options": [rescue(h) for h in state.options],
        "wrap_up_suggested": state.wrap_up_suggested,
    }


def _build_pcm(spec: Any, extra_bytes: int) -> bytes:
    """Rebuild a case's synthetic audio from its recorded description.

    Mirror of `GoldenExportTest.buildPcm`. `spec` is a list of
    `[frames, amplitude, half_period]` triples — `frames` blocks of 20 ms at
    16 kHz in which the signal alternates between `+amplitude` and `-amplitude`
    every `half_period` samples, so a frame's RMS is exactly `|amplitude|` and
    the zero-crossing rate is exactly `1/half_period`. Recording the description
    instead of 43 KB of base64 per second keeps the vectors readable and lets a
    case sit on a threshold on purpose.
    """
    samples_per_frame = 16_000 * 20 // 1_000
    out = bytearray()
    index = 0
    for part in spec or []:
        frames, amplitude, half_period = int(part[0]), int(part[1]), max(1, int(part[2]))
        for _ in range(frames * samples_per_frame):
            value = amplitude if (index // half_period) % 2 == 0 else -amplitude
            out += (value & 0xFFFF).to_bytes(2, "little")
            index += 1
    out += b"\x7f" * int(extra_bytes or 0)
    return bytes(out)


def _pcm_self_check(module: Any, args: dict) -> Any:
    """Pin the shared builder itself.

    Both harnesses have to construct identical audio from the same description,
    and nothing else in the vector would notice if they stopped agreeing — every
    downstream case would just fail at once with no indication why. This case
    fails first and says so.
    """
    import base64

    return base64.b64encode(_build_pcm(args.get("spec"), args.get("extra_bytes", 0))).decode()


def _trim_edge_silence(module: Any, args: dict) -> Any:
    """Audio in, audio out; JSON carries neither, so both cross as base64."""
    import base64

    pcm = _build_pcm(args.get("spec"), args.get("extra_bytes", 0))
    return base64.b64encode(module.trim_edge_silence(pcm)).decode()


def _safety_timeline(module: Any, args: dict) -> Any:
    """Replay a scripted session against a fake clock.

    The echo tail and the quiet-mic timer are the two things a live test could
    only observe approximately; driving the clock makes them exact, and every
    answer this state machine gets wrong is otherwise silent.
    """
    clock = {"millis": 0}
    safety = module.VoiceSessionSafety(now_nanos=lambda: clock["millis"] * 1_000_000)
    loud = bytes(0x00 if index % 2 == 0 else 0x40 for index in range(64))
    quiet = bytes(64)
    faint = bytes(0x80 if index % 2 == 0 else 0x00 for index in range(64))
    last_token = -1
    out: list = []
    for step in args.get("script") or []:
        clock["millis"] = int(step.get("at_millis", 0))
        op = step.get("op")
        if op == "start":
            safety.start_session()
            out.append("started")
        elif op == "stop":
            safety.stop_session()
            out.append("stopped")
        elif op == "audio_started":
            out.append(safety.mark_ai_audio_started())
        elif op == "turn_complete":
            last_token = safety.mark_ai_turn_complete()
            out.append(last_token)
        elif op == "turn_complete_if_active":
            token = safety.mark_ai_turn_complete_if_active()
            if token is not None:
                last_token = token
            out.append(token)
        elif op == "interrupted":
            last_token = safety.mark_ai_audio_interrupted()
            out.append(last_token)
        elif op == "can_announce_last":
            out.append(safety.can_announce_listening(last_token))
        elif op == "can_announce_stale":
            out.append(safety.can_announce_listening(last_token - 1))
        elif op == "mic_loud":
            out.append(safety.prepare_mic_chunk(loud) is loud)
        elif op == "mic_loud_no_echo_guard":
            out.append(safety.prepare_mic_chunk(loud, echo_prevention=False) is loud)
        elif op == "mic_quiet":
            out.append(safety.prepare_mic_chunk(quiet) is quiet)
        elif op == "mic_faint":
            out.append(safety.prepare_mic_chunk(faint) is faint)
        elif op == "mic_warning":
            out.append(safety.should_emit_mic_warning())
        elif op == "peak":
            out.append(safety.peak_mic_rms())
        else:
            out.append(f"unknown:{op}")
    return out


def _realtime(fn_name: str):
    def call(module: Any, args: dict) -> Any:
        from app.voice import realtime_protocol

        if fn_name == "ordered_gemini_live_candidates":
            return realtime_protocol.ordered_gemini_live_candidates(
                args.get("requested", ""), args.get("last_good"),
                args.get("static_chain") or [])
        return getattr(realtime_protocol, fn_name)(args.get("model", ""))
    return call


def _turn_transcript_buffer(module: Any, args: dict) -> Any:
    from app.voice.realtime_protocol import TurnTranscriptBuffer

    buffer = TurnTranscriptBuffer()
    for delta in args.get("deltas") or []:
        buffer.append(delta)
    not_empty_before = buffer.is_not_empty()
    taken = buffer.take(args.get("final_text"))
    return {
        "not_empty_before": not_empty_before,
        "taken": taken,
        "not_empty_after": buffer.is_not_empty(),
    }


def _phase_walk(module: Any, args: dict) -> Any:
    tracker = module.InterviewPhaseTracker(
        {"chief_complaint": args.get("chief_complaint", "")})
    phases = []
    for turn in args.get("turns") or []:
        tracker.update_from_turn(turn)
        phases.append(tracker.current_phase)
    progress = []
    for phase in range(5):
        p = tracker.phase_progress(phase)
        progress.append({
            "phase": phase,
            "status": p.get("status"),
            "covered": p.get("covered"),
            "total": p.get("total"),
            "complete": p.get("complete"),
        })
    hint = tracker.get_rescue_hint_parts()
    return {
        "phase_after_each_turn": phases,
        "final_phase": tracker.current_phase,
        "asked_items": sorted(tracker.asked_items),
        "progress": progress,
        "hint_category": hint.category,
        "hint_question": hint.question,
        "hint_reason": hint.reason,
        "hint_domain_key": hint.domain_key,
    }


def _phase_hint_options(module: Any, args: dict) -> Any:
    tracker = module.InterviewPhaseTracker(
        {"chief_complaint": args.get("chief_complaint", "chest pain for two hours")})
    for turn in args.get("turns") or []:
        tracker.update_from_turn(turn)
    return [
        {
            "category": option.category,
            "question": option.question,
            "reason": option.reason,
            "domain_key": option.domain_key,
        }
        for option in tracker.get_rescue_hint_options(int(args.get("limit", 3)))
    ]


def _trim_flush_padding(module: Any, args: dict) -> Any:
    """Samples in, samples out: JSON carries neither PCM nor bytes."""
    import struct

    samples = [int(s) for s in (args.get("samples") or [])]
    pcm = struct.pack(f"<{len(samples)}h", *samples)
    trimmed = module.trim_flush_padding(pcm, int(args.get("rate", 16_000)))
    return list(struct.unpack(f"<{len(trimmed) // 2}h", trimmed))


def _learning_roadmap(module: Any, args: dict) -> Any:
    """Recorded without `error_stats`: the desktop takes it, Kotlin has no such
    parameter, and a vector that fed it would be pinning a desktop-only input."""
    cards = module.build_us_clinical_english_roadmap(
        args.get("sessions") or [],
        due_count=int(args.get("due_count", 0)),
        max_items=int(args.get("max_items", 4)),
    )
    out = []
    for card in cards:
        route = card.get("route") or {}
        out.append({
            "key": card.get("key"),
            "title": card.get("title"),
            "target": card.get("target"),
            "cta": card.get("cta"),
            "reason": card.get("reason"),
            "status": card.get("status"),
            "priority": card.get("priority"),
            "route": {
                "tab": route.get("tab"),
                "system": route.get("system"),
                "case_id": route.get("case_id"),
                "action": route.get("action"),
                "category": route.get("category"),
            },
        })
    return out


def _reconnect_should_retry(module: Any, args: dict) -> Any:
    return module.should_retry(
        int(args.get("attempt", 0)),
        bool(args.get("running")),
        bool(args.get("normal_closure")),
    )


def _openai_realtime_usage(module: Any, args: dict) -> Any:
    usage = module.parse_openai_realtime_usage(args.get("event") or {}, args.get("model", ""))
    if usage is None:
        return None
    return {
        "provider": usage.provider,
        "model": usage.model,
        "input_text_tokens": usage.input_text_tokens,
        "input_audio_tokens": usage.input_audio_tokens,
        "output_text_tokens": usage.output_text_tokens,
        "output_audio_tokens": usage.output_audio_tokens,
        "cached_input_text_tokens": usage.cached_input_text_tokens,
        "cached_input_audio_tokens": usage.cached_input_audio_tokens,
        "thinking_tokens": usage.thinking_tokens,
    }


def _gemini_live_usage(module: Any, args: dict) -> Any:
    usage = module.parse_gemini_live_usage(args.get("metadata") or {}, args.get("model", ""))
    return {
        "provider": usage.provider,
        "model": usage.model,
        "input_text_tokens": usage.input_text_tokens,
        "input_audio_tokens": usage.input_audio_tokens,
        "output_text_tokens": usage.output_text_tokens,
        "output_audio_tokens": usage.output_audio_tokens,
        "cached_input_text_tokens": usage.cached_input_text_tokens,
        "cached_input_audio_tokens": usage.cached_input_audio_tokens,
        "thinking_tokens": usage.thinking_tokens,
    }


def _profile_metadata(module: Any, args: dict) -> Any:
    meta = module.profile_metadata(args.get("profile", ""))
    return {
        "label": meta.get("label"),
        "target_snr_db": meta.get("target_snr_db"),
        "description": meta.get("description"),
    }


def _telephone_bandlimit(module: Any, args: dict) -> Any:
    import base64

    pcm = _build_pcm(args.get("spec"), args.get("extra_bytes", 0))
    return base64.b64encode(
        module.telephone_bandlimit(pcm, int(args.get("sample_rate", 0)))).decode()


def _measure_pcm(module: Any, args: dict) -> Any:
    """dBFS to three decimals — far finer than audible, coarser than a last bit."""
    import math

    pcm = _build_pcm(args.get("spec"), args.get("extra_bytes", 0))
    measured = module.measure_pcm(pcm, int(args.get("sample_rate", 0)))

    def round3(value):
        if isinstance(value, float):
            return math.floor(value * 1000.0 + 0.5) / 1000.0
        return value

    return {
        "duration_seconds": round3(measured.get("duration_seconds")),
        "rms_dbfs": round3(measured.get("rms_dbfs")),
        "peak_dbfs": round3(measured.get("peak_dbfs")),
        "clipped_samples": measured.get("clipped_samples"),
    }


def _environment_is_passthrough(module: Any, args: dict) -> Any:
    pcm = _build_pcm(args.get("spec"), 0)
    return module.apply_environment(pcm, 16_000, args.get("profile", ""), "seed") == pcm


def _wsola_geometry(module: Any, args: dict) -> Any:
    stretcher = module.StreamingTimeStretcher(int(args.get("sample_rate", 0)))
    return {"hop": stretcher._hop, "frame": stretcher._frame, "tol": stretcher._tol}


def _wsola_snap(module: Any, args: dict) -> Any:
    stretcher = module.StreamingTimeStretcher(24_000)
    stretcher.set_speed(float(args.get("requested")))
    return stretcher.speed


def _wsola_streamed(module: Any, args: dict) -> Any:
    """Feed the same audio in successive process() calls.

    A single-shot call never exercises the stretcher's own buffering — the input
    trim that keeps `tol` samples of left context for the next chunk's
    similarity search, and the position rebasing that goes with it.
    """
    stretcher = module.StreamingTimeStretcher(int(args.get("sample_rate", 0)))
    stretcher.set_speed(float(args.get("speed", 1.0)))
    pcm = _build_pcm(args.get("spec"), 0)
    chunks = int(args.get("chunks", 1))
    per = ((len(pcm) // chunks) // 2) * 2
    out = bytearray()
    offset = 0
    for n in range(chunks):
        end = len(pcm) if n == chunks - 1 else min(len(pcm), offset + per)
        out += stretcher.process(bytes(pcm[offset:end]))
        offset = end
    return _wsola_digest(bytes(out))


def _wsola_digest(pcm: bytes) -> Any:
    import math

    values = [
        int.from_bytes(pcm[i:i + 2], "little", signed=True)
        for i in range(0, len(pcm) - 1, 2)
    ]
    count = len(values)
    peak = max((abs(v) for v in values), default=0)
    rms = 0.0 if not count else float(
        math.floor(math.sqrt(sum(float(v) * v for v in values) / count) + 0.5))
    # `>>` on a negative int floors in both languages, matching Kotlin's `shr`.
    return {
        "samples": count,
        "peak": peak,
        "rms": rms,
        "head": [v >> 6 for v in values[:8]],
        "tail": [v >> 6 for v in values[max(0, count - 8):]],
    }


def _wsola_stretch(module: Any, args: dict) -> Any:
    """Coarse digest of one stretched buffer — see the exporter for why coarse.

    Byte-exact audio is not a fair cross-language expectation: both sides
    cross-fade in 32-bit floats and `cos` at float32 differs in the last bit
    between Kotlin and numpy. The sample count is exact, because that is the
    property speed changes.
    """
    stretcher = module.StreamingTimeStretcher(int(args.get("sample_rate", 0)))
    stretcher.set_speed(float(args.get("speed", 1.0)))
    pcm = stretcher.process(_build_pcm(args.get("spec"), 0))
    if args.get("finish"):
        pcm += stretcher.finish()

    return _wsola_digest(pcm)


def _mock_script(fn: str):
    """Module-level script helpers — same names on both sides, plain kwargs.

    `case` crosses as a parsed object rather than a JSON string: the desktop
    carries cases as dicts everywhere, so a string arg would force the port
    through a re-parse only the Kotlin side performs (same call the
    guided_cue_engine vectors make).
    """
    def run(module: Any, args: dict) -> Any:
        if fn == "prompt_opener":
            return module.prompt_opener(args.get("system_prompt", ""))
        if fn == "prompt_rapid_questions":
            return module.prompt_rapid_questions(args.get("system_prompt", ""))
        if fn == "survival_script":
            return module.survival_script(
                args.get("case") or {}, args.get("system_prompt", ""))
        if fn == "lounge_script":
            return module.lounge_script(args.get("case") or {})
        return module.pick_script(
            args.get("mode", ""), args.get("case_id", ""),
            args.get("case") or {}, args.get("system_prompt", ""))
    return run


def _speed_plan(module: Any, args: dict) -> Any:
    """Record the plan as a dict — the ports return a dataclass, not a mapping.

    `requested` is coerced with float() rather than passed through, so the NaN
    case (recorded as the string "nan" because JSON cannot carry a non-finite
    number) reaches the port as the NaN it is about.
    """
    plan = module.plan_playback_speed(args.get("backend", ""), float(args.get("requested")))
    return {
        "requested": plan.requested,
        "provider_speed": plan.provider_speed,
        "local_speed": plan.local_speed,
        "buffer_full_turn": plan.buffer_full_turn,
        "experimental": plan.experimental,
        "explanation": plan.explanation,
    }


def _capabilities_for(module: Any, args: dict) -> Any:
    caps = module.capabilities_for(args.get("backend", ""))
    return {
        "backend": caps.backend,
        "display_name": caps.display_name,
        "native_speed_min": caps.native_speed_min,
        "native_speed_max": caps.native_speed_max,
        "native_speed_turn_boundary_only": caps.native_speed_turn_boundary_only,
        "accent_control": caps.accent_control,
        "voice_control": caps.voice_control,
        "local_speed_buffering": caps.local_speed_buffering,
        "has_native_speed": caps.has_native_speed,
    }


def _mic_level(module: Any, args: dict) -> Any:
    """Same synthetic-audio description the learner-audio vectors use.

    Kotlin's `pcm16MicLevel` returns a Float and this port returns a double;
    canon()'s six-decimal formatting is wider than the gap between them, so the
    vectors compare the reading rather than the storage width.
    """
    from app.voice.mic_level import pcm16_mic_level

    pcm = _build_pcm(args.get("spec"), args.get("extra_bytes", 0))
    return pcm16_mic_level(pcm)


def _voice_for_key(module: Any, args: dict) -> Any:
    from app.voice import voice_catalog

    option = voice_catalog.voice_for_key(
        args.get("provider", ""), args.get("seed_key", ""),
        voice_catalog.parse_gender(args.get("gender")))
    return {"name": option.name, "gender": option.gender.value}


def _gender_constraint(module: Any, args: dict) -> Any:
    from app.voice import voice_catalog

    gender = voice_catalog.gender_constraint_for(
        args.get("mode", ""), args.get("case_json", ""))
    return None if gender is None else gender.value


def _voices_for(module: Any, args: dict) -> Any:
    from app.voice import voice_catalog

    return [{"name": v.name, "gender": v.gender.value}
            for v in voice_catalog.voices_for(args.get("provider", ""))]


def _voice_pricing(module: Any, args: dict) -> Any:
    p = module.lookup_voice_model_pricing(args.get("provider", ""), args.get("model", ""))
    return {
        "provider": p.provider,
        "aliases": list(p.aliases),
        "text_input": p.text_input_price_per_1m,
        "audio_input": p.audio_input_price_per_1m,
        "text_output": p.text_output_price_per_1m,
        "audio_output": p.audio_output_price_per_1m,
        "cached_text_input": p.cached_text_input_price_per_1m,
        "cached_audio_input": p.cached_audio_input_price_per_1m,
    }


def _model_pricing(module: Any, args: dict) -> Any:
    p = module.lookup_model_pricing(args.get("model", ""))
    if p is None:
        return None
    return {
        "provider": p.provider,
        "display_name": p.display_name,
        "input": p.input_price_per_1m,
        "output": p.output_price_per_1m,
        "cache": p.cache_price_per_1m,
    }


def _voice_cost(module: Any, args: dict) -> Any:
    from app.voice.voice_api_usage import VoiceApiUsage

    return module.compute_voice_cost(VoiceApiUsage(
        provider=args.get("provider", ""),
        model=args.get("model", ""),
        input_text_tokens=args.get("input_text_tokens", 0),
        input_audio_tokens=args.get("input_audio_tokens", 0),
        output_text_tokens=args.get("output_text_tokens", 0),
        output_audio_tokens=args.get("output_audio_tokens", 0),
        cached_input_text_tokens=args.get("cached_input_text_tokens", 0),
        cached_input_audio_tokens=args.get("cached_input_audio_tokens", 0),
        thinking_tokens=args.get("thinking_tokens", 0),
    ))


def _live_cost(module: Any, args: dict) -> Any:
    """The compounding walk is the part most likely to drift silently: a wrong
    total is still a plausible number, so all three outputs are compared."""
    turns = [module.VoiceTurn(t.get("role", ""), t.get("text", ""))
             for t in (args.get("turns") or [])]
    estimate = module.estimate_gemini_live_cost(
        turns,
        args.get("duration_seconds", 0),
        args.get("model", ""),
        args.get("system_prompt_chars", module.DEFAULT_SYSTEM_PROMPT_CHARS),
    )
    return {
        "cost_usd": estimate.cost_usd,
        "input_tokens": estimate.input_tokens,
        "output_tokens": estimate.output_tokens,
    }


def _gemini_projection(module: Any, args: dict) -> Any:
    return module.compute_gemini_voice_cost(
        args.get("duration_seconds", 0), args.get("output_chars", 0), args.get("model", ""))


def _gemini_voice_cost_parity(module: Any, args: dict) -> Any:
    """The frozen vector records the pre-LOG-22 formula, so it is compared against
    the shim both ports keep for exactly that purpose — not against the Live walk
    that replaced it. Mirrors CostTrackerGoldenTest's own dispatch."""
    return module.compute_gemini_voice_cost_python_parity(
        args.get("duration_seconds", 0), args.get("output_chars", 0))


def _open_book_ask(ask: Any) -> dict:
    return {
        "objective": ask.objective,
        "say": ask.say,
        "domains": list(ask.domains),
        "keywords": list(ask.keywords),
    }


def _open_book_line(line: Any) -> dict:
    return {
        "move": line.move.key,
        "say": line.say,
        "point": line.point,
        "chart_note": line.chart_note,
        "has_blank": line.has_blank,
    }


def _open_book_card_projection(card: Any) -> Any:
    """The card as the vector records it — every derived property included.

    `max_level` and `first_level` are computed, not stored, and a port can get
    the stored fields right while deciding the ladder wrong. Projecting them
    means a case that should stop at CHECKLIST cannot silently offer SCRIPT.
    """
    if card is None:
        return None
    closing = None
    if card.closing is not None:
        closing = {
            "authored": card.closing.authored,
            "moves": [move.key for move in card.closing.moves],
            "lines": [_open_book_line(line) for line in card.closing.lines],
        }
    return {
        "case_id": card.case_id,
        "diagnosis": card.diagnosis,
        "one_liner": card.one_liner,
        "shortlist": list(card.shortlist),
        "must_ask": [_open_book_ask(ask) for ask in card.must_ask],
        "red_flags": list(card.red_flags),
        "authored": card.authored,
        "has_shortlist": card.has_shortlist,
        "has_closing": card.has_closing,
        "max_level": card.max_level.step,
        "first_level": card.first_level.step,
        "closing": closing,
    }


def _open_book_card(module: Any, args: dict) -> Any:
    return _open_book_card_projection(module.card_for(args.get("case_json", "")))


def _open_book_should_hold_mic(module: Any, args: dict) -> Any:
    return module.should_hold_mic(
        module.OpenBookMicPolicy.of(args.get("policy")),
        module.OpenBookLevel.of(args.get("level", 0)),
        module.ClosingLevel.of(args.get("closing_level", 0)),
    )


def _open_book_level_of(module: Any, args: dict) -> Any:
    return module.OpenBookLevel.of(args.get("step", 0)).step


def _open_book_next_level(module: Any, args: dict) -> Any:
    card = module.card_for(args.get("case_json", ""))
    if card is None:
        return None
    level = card.next_level(module.OpenBookLevel.of(args.get("current", 0)))
    return None if level is None else level.step


def _open_book_next_closing(module: Any, args: dict) -> Any:
    card = module.card_for(args.get("case_json", ""))
    if card is None:
        return None
    level = card.next_closing_level(module.ClosingLevel.of(args.get("current", 0)))
    return None if level is None else level.step


def _build_eval_prompts(module: Any, args: dict) -> Any:
    """Kotlin returns a Pair; the vector records it as a two-key map."""
    system, user = module.build_eval_prompts(
        args.get("transcript", ""),
        args.get("case_json", ""),
        args.get("native_language", ""),
        args.get("domain", "clinical"),
        args.get("rubric_context", ""),
    )
    return {"system": system, "user": user}


def _normalize_for_speech(module: Any, args: dict) -> Any:
    """Same builder as LOG-30's cases; audio crosses the vector as base64."""
    import base64

    pcm = _build_pcm(args.get("spec"), args.get("extra_bytes", 0))
    return base64.b64encode(
        module.normalize_for_speech(pcm, args.get("sample_rate", 16_000))).decode()


def _analyze_audio_quality(module: Any, args: dict) -> Any:
    """Same builder, and the verdict already matches Kotlin's field order."""
    pcm = _build_pcm(args.get("spec"), args.get("extra_bytes", 0))
    return module.analyze(pcm, args.get("sample_rate", 16_000))


# (golden module, fn) -> callable(module, args). Only for calls the default
# keyword dispatch cannot reach, or whose return shape needs the same reduction
# the Kotlin exporter applied. Each one says why.
class _ScriptedRandom:
    """A source of draws recorded in the vector rather than seeded — ledger LOG-13.

    Two languages' PRNGs never agree, but *which* draws a module takes, and in
    what order, is behaviour worth pinning: a refactor that shuffles before it
    picks, or that draws for a slot it then leaves alone, changes what the learner
    is handed. `GoldenExportTest.kt` implements this same rule, and the
    `scripted_random` cases pin the driver itself so a divergence here fails on
    its own rather than breaking every case that uses it (the LOG-30 `build_pcm`
    lesson).
    """

    def __init__(self, draws: Any) -> None:
        self._draws = list(draws or [])
        self._index = 0

    def next_int(self, bound: int) -> int:
        if not self._draws:
            return 0
        draw = self._draws[self._index % len(self._draws)]
        self._index += 1
        # Python's `%` already floors for a positive bound, which is what
        # Math.floorMod gives the Kotlin side.
        return draw % bound


def _scene_outcome(module: Any, wire: str) -> Any:
    for entry in module.SceneTransitionOutcome:
        if entry.wire == wire:
            return entry
    raise KeyError(f"unknown scene-transition outcome: {wire}")


def _scene_proposal(module: Any, raw: dict) -> Any:
    """Rebuild a proposal from its recorded fields.

    JSON has no place to put the enum, so the vector carries the wire word and
    both harnesses reconstruct the value object from it.
    """
    return module.SceneTransitionProposal(
        id=raw["id"],
        type=module.SceneTransitionType.from_wire(raw["type"]),
        title=raw["title"],
        description=raw["description"],
        new_character_role=raw["new_character_role"],
        place=raw["place"],
        requested_by_user=raw["requested_by_user"],
        name=raw["name"],
    )


def _scene_proposal_projection(proposal: Any) -> dict:
    return {
        "id": proposal.id,
        "type": proposal.type.wire,
        "title": proposal.title,
        "description": proposal.description,
        "new_character_role": proposal.new_character_role,
        "place": proposal.place,
        "requested_by_user": proposal.requested_by_user,
        "name": proposal.name,
        "requires_reconnect": proposal.type.requires_reconnect,
    }


def _scene_type_from_wire(module: Any, args: dict) -> Any:
    found = module.SceneTransitionType.from_wire(args.get("value"))
    if found is None:
        return None
    return {"wire": found.wire, "requires_reconnect": found.requires_reconnect}


def _scene_outcome_detail(module: Any, args: dict) -> Any:
    outcome = _scene_outcome(module, args["outcome"])
    return {
        "wire": outcome.wire,
        "is_accepted": outcome.is_accepted,
        "note": outcome.note,
        "scheduling": outcome.scheduling,
    }


def _scene_tools_declaration(module: Any, args: dict) -> Any:
    """The declaration is a blob Kotlin builds with `org.json`; compare it sorted."""
    import json

    built = module.tools_declaration(args["non_blocking"])
    return _sorted_json(json.dumps(built, ensure_ascii=False))


def _scene_parse_tool_call(module: Any, args: dict) -> Any:
    return [_scene_proposal_projection(p) for p in module.parse_tool_call(args["message"])]


def _scene_build_tool_response(module: Any, args: dict) -> Any:
    outcome = _scene_outcome(module, args["outcome"])
    return _sorted_json(
        module.build_tool_response(
            args["id"], args["name"], outcome, args["non_blocking"], args.get("note")
        )
    )


def _scene_rejection(module: Any, args: dict) -> Any:
    return module.rejection_reason_for(
        _scene_proposal(module, args["proposal"]), args["is_with_stand_in_character"]
    )


def _scene_stage_direction(module: Any, args: dict) -> Any:
    return module.stage_direction_for(_scene_proposal(module, args["proposal"]))


def _scene_transcript_line(module: Any, args: dict) -> Any:
    return module.transcript_line_for(
        _scene_proposal(module, args["proposal"]), args.get("relay_facts") or []
    )


def _scene_recap(module: Any, args: dict) -> Any:
    return module.scene_recap_for(
        [_scene_proposal(module, raw) for raw in args.get("proposals") or []]
    )


def _scene_compress(module: Any, args: dict) -> Any:
    """Kotlin's `Pair` and Python's tuple canonicalise differently; JSON carries pairs as arrays."""
    turns = [(role, text) for role, text in args["turns"]]
    compressed = module.compress_seed_turns(
        turns, args["verbatim_turns"], args["max_digest_chars"], args["model_speaker_label"]
    )
    return [[role, text] for role, text in compressed]


def _scene_gate_replay(module: Any, args: dict) -> Any:
    """Drive the gate through the recorded sequence.

    The gate is stateful and every limit it enforces is about *when* a proposal
    arrived relative to the ones before it, so a vector has to record the sequence
    that produced the decision, not a single call. The Kotlin exporter drives it
    identically.
    """
    gate = module.SceneTransitionGate(
        max_proposals=args["max_proposals"],
        cooldown_millis=args["cooldown_millis"],
        lead_in_millis=args["lead_in_millis"],
    )
    results = []
    for step in args["steps"]:
        transition_type = module.SceneTransitionType.from_wire(step["type"])
        now = step["now"]
        requested = step["requested"]
        operation = step["op"]
        if operation == "start":
            gate.mark_session_start(now)
            results.append(None)
        elif operation == "refund":
            gate.refund_unanswered(transition_type, requested)
            results.append(None)
        else:
            admission = gate.admit(transition_type, now, requested)
            results.append({
                "admission": admission.name,
                "is_admitted": admission.is_admitted,
                "refusal": None if admission.is_admitted else admission.refusal_outcome.wire,
            })
    return results


def _scene_scripted_random(module: Any, args: dict) -> Any:
    random = _ScriptedRandom(args["draws"])
    return [random.next_int(bound) for bound in args["bounds"]]


def _scene_shuffled(module: Any, args: dict) -> Any:
    return module.shuffled(args["items"], _ScriptedRandom(args["draws"]))


def _scene_menu_for(module: Any, args: dict) -> Any:
    menu = module.parse(args["text"]).menu_for(args.get("category"))
    return {
        "moves": [option.id for option in menu.moves],
        "time_skips": [option.id for option in menu.time_skips],
        "new_characters": [option.id for option in menu.new_characters],
        "errands": [option.id for option in menu.errands],
        "is_empty": menu.is_empty,
    }


def _scene_prompt_block(module: Any, args: dict) -> Any:
    return module.parse(args["text"]).prompt_block_for(args.get("category"))


def _scene_errand_facts(module: Any, args: dict) -> Any:
    return module.parse(args["text"]).errand_facts(
        args.get("category"), args["place"], args["count"], _ScriptedRandom(args["draws"])
    )


def _scene_fill_slots(module: Any, args: dict) -> Any:
    return module.parse(args["text"]).fill_slots(
        args["template"], _ScriptedRandom(args["draws"])
    )



# ── LOG-31: the api/ package ────────────────────────────────────────────────
# Byte arrays travel through the vectors as unsigned-int lists (`canon` cannot
# serialize bytes, and JSON has no byte type). The Kotlin exporter applies the
# identical conversion on both the argument and the result.

def _ints_to_bytes(values: Any) -> bytes:
    return bytes(int(v) & 0xFF for v in values)


def _bytes_to_ints(data: bytes) -> list:
    return list(data)


def _usage_map(usage: Any) -> dict:
    return {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cached_tokens": usage.cached_tokens,
        "model_used": usage.model_used,
    }


def _api_user_message(module: Any, args: dict) -> Any:
    """Kotlin hands `userMessage` a bare Throwable; the vector carries its text."""
    return module.user_message(RuntimeError(args["message"]))


def _api_user_message_http(module: Any, args: dict) -> Any:
    return module.user_message(
        module.from_http_response(args["provider"], args["status_code"], args["raw"])
    )


def _api_is_quota_http(module: Any, args: dict) -> Any:
    return module.is_quota(module.from_http_response("P", args["status_code"], args["raw"]))


def _api_is_temporary_http(module: Any, args: dict) -> Any:
    return module.is_temporary(module.from_http_response("P", args["status_code"], args["raw"]))


def _api_is_temporary(module: Any, args: dict) -> Any:
    return module.is_temporary(RuntimeError(args["message"]))


def _api_all_models_unavailable(module: Any, args: dict) -> Any:
    error = module.all_models_unavailable()
    return {
        "kind": error.kind,
        "status_code": error.status_code,
        "exhausted": error.exhausted_fallback_chain,
        "message": str(error),
    }


def _gemini_containerize(module: Any, args: dict) -> Any:
    data, mime = module.containerize_inline_audio(
        _ints_to_bytes(args["audio"]), args["mime_type"]
    )
    return [_bytes_to_ints(data), mime]


def _gemini_is_wav(module: Any, args: dict) -> Any:
    return module.is_wav(_ints_to_bytes(args["audio"]))


def _gemini_unwrap_wav(module: Any, args: dict) -> Any:
    frames, rate = module.unwrap_wav(_ints_to_bytes(args["audio"]))
    return [_bytes_to_ints(frames), rate]


def _gemini_parse_usage(module: Any, args: dict) -> Any:
    return _usage_map(module.parse_usage_metadata(args["usage_meta"], args["model"]))


def _gemini_model_chain(module: Any, args: dict) -> Any:
    return {
        "free_tier": module.GEMINI_FREE_TIER_MODEL_CHAIN,
        "audio": module.GEMINI_AUDIO_ANALYSIS_FALLBACKS,
        "coverage": module.GEMINI_COVERAGE_MODEL_CHAIN,
    }[args["name"]]


def _gemini_fallback_walk(module: Any, args: dict) -> Any:
    """Drive the chain walk with a block that fails for the named models.

    `failure_kind` selects how the block fails, which is the whole point of the
    case: a classified 429/404 is walked past, a plain bad-request is not.
    """
    from app.api import errors

    failing = set(args["failing_models"])
    kind = args["failure_kind"]

    def block(model: str):
        if model in failing:
            if kind == "quota":
                raise errors.from_http_response("Gemini", 429, "")
            if kind == "missing":
                raise errors.from_http_response("Gemini", 404, "")
            if kind == "message_404":
                raise RuntimeError("HTTP 404 model not found")
            raise RuntimeError("bad request, invalid argument")
        return model

    return module.with_gemini_model_fallback(args["start_model"], args["fallback_chain"], block)


def _gemini_analysis_walk(module: Any, args: dict) -> Any:
    """Replay a scripted sequence of attempts through the real retry/discard walk.

    One script entry per attempt, consumed in order across the whole chain. Past
    the end the stub returns an empty body, which reads as broken JSON and keeps
    the walk moving — the same exhaustion rule the Kotlin exporter uses.
    """
    from app.api import errors

    remaining = list(args["script"])

    def call(_api_key, model, _prompt, _system_prompt):
        step = remaining.pop(0) if remaining else None
        if step is None:
            return "", errors.LlmUsage(model_used=model), ""
        if "error" in step:
            raise RuntimeError(step["error"])
        return (
            step["text"],
            errors.LlmUsage(
                input_tokens=int(step.get("input") or 0),
                output_tokens=int(step.get("output") or 0),
                cached_tokens=int(step.get("cached") or 0),
                model_used=model,
            ),
            step.get("finish") or "",
        )

    text, usage = module.evaluate_prompts_with_usage(
        "key", args["model"], "sys", "prompt", _call=call
    )
    return {"text": text, "usage": _usage_map(usage)}


def _azure_assessment_config(module: Any, args: dict) -> Any:
    """Decode the Base64 header back to its config, key-sorted.

    The Base64 string itself is not compared: Kotlin builds it with `org.json`,
    whose `JSONObject` is HashMap-backed, so its byte order is not a property
    either language controls. The config's content is.
    """
    import base64
    import json

    decoded = base64.b64decode(module.pronunciation_assessment_header(args["reference_text"]))
    parsed = json.loads(decoded.decode("utf-8"))
    return {key: parsed[key] for key in sorted(parsed)}


def _azure_blind(module: Any, args: dict) -> Any:
    parsed = module.parse_blind_response(args["raw"])
    if parsed is None:
        return None
    return {
        "text": parsed.text,
        "confidence": parsed.confidence,
        "uncertain_words": parsed.uncertain_words,
    }


def _azure_pronunciation(module: Any, args: dict) -> Any:
    parsed = module.parse_pronunciation_response(args["raw"])
    if parsed is None:
        return None
    return {
        "recognized_text": parsed.recognized_text,
        "words": [
            {
                "word": word.word,
                "accuracy": word.accuracy,
                "error_type": word.error_type,
                "start_ms": word.start_ms,
                "end_ms": word.end_ms,
                "phonemes": [
                    {"phoneme": p.phoneme, "accuracy": p.accuracy} for p in word.phonemes
                ],
            }
            for word in parsed.words
        ],
    }


def _models_verify(module: Any, args: dict) -> Any:
    return module.verify_and_fetch_models(args["provider"], args["api_key"]).as_dict()


def _claude_build_payload(module: Any, args: dict) -> Any:
    payload = module.build_payload(
        args["model"], args["prompt"], args["system_prompt"], args["temperature"]
    )

    def sort_value(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: sort_value(value[key]) for key in sorted(value)}
        if isinstance(value, list):
            return [sort_value(item) for item in value]
        return value

    return sort_value(payload)


# ── LOG-04: the pronunciation lab engine ────────────────────────────────────
# Sources and blind observations are rich objects; the vectors carry the plain
# fields and each side rebuilds the object the same way. For an observation that
# means re-running the intelligibility comparator, exactly as the Kotlin exporter
# does — the derived fields are not recorded, they are recomputed.

def _sort_deep(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _sort_deep(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_sort_deep(item) for item in value]
    return value


def _pron_source(module: Any, arg: dict):
    size = int(arg["byte_size"])
    return module.PronunciationAudioSource(
        turn_index=int(arg["turn_index"]),
        transcript_text=arg["transcript_text"],
        byte_size=size,
        mime_type=arg.get("mime_type") or "audio/wav",
        load_audio=lambda: bytes(size),
    )


def _pron_sources(module: Any, args: dict, key: str = "sources") -> list:
    return [_pron_source(module, item) for item in args.get(key) or []]


def _pron_observation(module: Any, arg: dict):
    from app.analysis import intelligibility_assessment as intelligibility

    uncertain = list(arg.get("uncertain_words") or [])
    assessment = intelligibility.assess(
        expected=arg["expected_transcript"],
        heard=arg["heard_transcript"],
        uncertain_words=uncertain,
        comprehensibility=int(arg["comprehensibility"]),
        confidence=float(arg["confidence"]),
        critical_items_clear=bool(arg["critical_items_clear"]),
    )
    return module.BlindIntelligibilityObservation(
        turn_index=int(arg["turn_index"]),
        expected_transcript=arg["expected_transcript"],
        heard_transcript=arg["heard_transcript"],
        uncertain_words=uncertain,
        comprehensibility=int(arg["comprehensibility"]),
        confidence=float(arg["confidence"]),
        critical_items_clear=bool(arg["critical_items_clear"]),
        word_match_rate=assessment["word_match_rate"],
        critical_differences=assessment["critical_differences"],
        outcome=assessment["outcome"],
    )


def _pron_observations(module: Any, args: dict, key: str = "blind_observations") -> list:
    return [_pron_observation(module, item) for item in args.get(key) or []]


def _pron_correction(module: Any, arg: dict):
    return module.PronunciationCorrection(
        turn_index=arg.get("turn_index"),
        original=arg["original"],
        corrected=arg["corrected"],
        explanation=arg["explanation"],
        category=arg.get("category") or "pronunciation",
        severity=arg.get("severity") or "moderate",
        confidence=1.0 if arg.get("confidence") is None else float(arg["confidence"]),
        pattern=arg.get("pattern") or "other",
        start_ms=arg.get("start_ms"),
        end_ms=arg.get("end_ms"),
    )


def _correction_map(correction: Any) -> dict:
    return {
        "turn_index": correction.turn_index,
        "original": correction.original,
        "corrected": correction.corrected,
        "explanation": correction.explanation,
        "category": correction.category,
        "severity": correction.severity,
        "confidence": correction.confidence,
        "pattern": correction.pattern,
        "start_ms": correction.start_ms,
        "end_ms": correction.end_ms,
    }


def _observation_map(observation: Any) -> dict:
    return {
        "turn_index": observation.turn_index,
        "expected_transcript": observation.expected_transcript,
        "heard_transcript": observation.heard_transcript,
        "uncertain_words": observation.uncertain_words,
        "comprehensibility": observation.comprehensibility,
        "confidence": observation.confidence,
        "critical_items_clear": observation.critical_items_clear,
        "word_match_rate": observation.word_match_rate,
        "outcome": observation.outcome,
        "understood": observation.understood,
        "critical_differences": [
            {
                "type": difference.get("type"),
                "expected": difference.get("expected"),
                "heard": difference.get("heard"),
            }
            for difference in observation.critical_differences
        ],
    }


def _pron_schema(module: Any, args: dict) -> Any:
    schema = (
        module.blind_response_schema() if args["which"] == "blind"
        else module.response_schema()
    )
    return _sort_deep(schema)


def _pron_blind_prompt(module: Any, args: dict) -> Any:
    return module.build_blind_prompt(_pron_sources(module, args), args["domain"])


def _pron_batch_prompt(module: Any, args: dict) -> Any:
    return module.build_batch_prompt(
        _pron_sources(module, args),
        args["l1_lang"],
        args["domain"],
        _pron_observations(module, args),
        args["explanation_language"],
    )


def _normalize_json_lines(prompt: str) -> str:
    """Re-emit each embedded JSON evidence line with sorted keys.

    Android builds those lines with `org.json`, whose `JSONObject` is
    HashMap-backed: the key order in the prompt it sends is an artifact of Java's
    hashing, not a decision either app made. Sorting both sides compares the
    evidence, which is the behaviour. The Kotlin exporter applies the identical
    reduction.
    """
    import json as _json

    lines = []
    for line in prompt.splitlines():
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                parsed = _json.loads(stripped)
            except ValueError:
                lines.append(line)
                continue
            indent = line[: len(line) - len(line.lstrip())]
            body = ",".join(
                _json.dumps(key, ensure_ascii=False) + ":"
                + _json.dumps(parsed[key], ensure_ascii=False)
                for key in sorted(parsed)
            )
            lines.append(f"{indent}{{{body}}}")
        else:
            lines.append(line)
    return "\n".join(lines)


def _pron_azure_prompt(module: Any, args: dict) -> Any:
    return _normalize_json_lines(module.build_azure_text_coaching_prompt(
        [_pron_correction(module, item) for item in args["findings"]],
        _pron_observations(module, args, "observations"),
        args["l1_lang"],
        args["explanation_language"],
    ))


def _pron_batch_sources(module: Any, args: dict) -> Any:
    batches = module.batch_sources(_pron_sources(module, args), args["max_bytes"])
    return [[source.turn_index for source in batch] for batch in batches]


def _pron_parse_blind(module: Any, args: dict) -> Any:
    parsed = module.parse_blind_response(args["raw"], _pron_sources(module, args))
    return [_observation_map(observation) for observation in parsed]


def _pron_parse_batch(module: Any, args: dict) -> Any:
    parsed = module.parse_batch_response(
        args["raw"], _pron_sources(module, args), _pron_observations(module, args)
    )
    return [_correction_map(correction) for correction in parsed]


def _pron_rank(module: Any, args: dict) -> Any:
    ranked = module.rank_corrections(
        [_pron_correction(module, item) for item in args["findings"]]
    )
    return [_correction_map(correction) for correction in ranked]


def _pron_metrics(module: Any, args: dict) -> Any:
    result = module.PronunciationAnalysisResult(
        corrections=[],
        blind_observations=_pron_observations(module, args),
        blind_model_used="m-blind",
        diagnostic_model_used="m-diag",
    )
    return _sort_deep(result.acoustic_metrics())


def _pron_azure_evidence(module: Any, args: dict) -> Any:
    from app.api import azure_speech

    raw = args["evidence"]
    evidence = azure_speech.AzurePronunciationEvidence(
        recognized_text=raw["recognized_text"],
        words=[
            azure_speech.AzureWordEvidence(
                word=word["word"],
                accuracy=word.get("accuracy"),
                error_type=word["error_type"],
                start_ms=word.get("start_ms"),
                end_ms=word.get("end_ms"),
                phonemes=[
                    azure_speech.AzurePhonemeEvidence(
                        phoneme=phoneme["phoneme"], accuracy=phoneme.get("accuracy")
                    )
                    for phoneme in (word.get("phonemes") or [])
                ],
            )
            for word in raw["words"]
        ],
    )
    corrections = module.corrections_from_azure_evidence(
        _pron_source(module, args["source"]),
        _pron_observation(module, args["blind"]),
        evidence,
    )
    return [_correction_map(correction) for correction in corrections]


# ── LOG-05: the speaking judges ─────────────────────────────────────────────

def _judgment_map(judgment: Any) -> dict:
    return {
        "pass": judgment.pass_,
        "feedback": judgment.feedback,
        "focus_words": judgment.focus_words,
        "outcome": judgment.outcome,
        "intended_text": judgment.intended_text,
        "heard_transcript": judgment.heard_transcript,
        "uncertain_words": judgment.uncertain_words,
        "critical_differences": [
            {
                "type": difference.get("type"),
                "expected": difference.get("expected"),
                "heard": difference.get("heard"),
            }
            for difference in judgment.critical_differences
        ],
    }


def _speaking_blind(module: Any, args: dict) -> Any:
    parsed = module.parse_blind_observation(args["raw"])
    if parsed is None:
        return None
    return {
        "heard_transcript": parsed.heard_transcript,
        "uncertain_words": parsed.uncertain_words,
        "comprehensibility": parsed.comprehensibility,
        "critical_items_clear": parsed.critical_items_clear,
        "confidence": parsed.confidence,
    }


def _speaking_judgment(module: Any, args: dict) -> Any:
    parsed = module.parse_judgment(args["raw"])
    return None if parsed is None else _judgment_map(parsed)


def _speaking_caps(module: Any, args: dict) -> Any:
    return {
        "min_audio_bytes": module.MIN_AUDIO_BYTES,
        "max_audio_bytes": module.MAX_AUDIO_BYTES,
    }


def _speaking_blind_prompt(module: Any, args: dict) -> Any:
    return module.build_blind_prompt()


# ── LOG-06: redo -> transfer ────────────────────────────────────────────────

def _redo_targets(module: Any, args: dict) -> Any:
    selected = module.select_redo_targets(
        [
            module.RedoTarget(
                original=item["original"],
                corrected=item["corrected"],
                explanation=item.get("explanation") or "",
                category=item.get("category") or "",
            )
            for item in args["candidates"]
        ],
        args["max_targets"],
    )
    return [target.as_dict() for target in selected]


def _redo_targets_default(module: Any, args: dict) -> Any:
    """No explicit cap, so DEFAULT_MAX_TARGETS is what decides."""
    selected = module.select_redo_targets([
        module.RedoTarget(
            original=item["original"],
            corrected=item["corrected"],
            explanation=item.get("explanation") or "",
            category=item.get("category") or "",
        )
        for item in args["candidates"]
    ])
    return [target.as_dict() for target in selected]


def _transfer_prompt(module: Any, args: dict) -> Any:
    return module.build_transfer_prompt(
        args["corrected"],
        args["domain"],
        args["variant_index"],
        args["category"],
        args["pattern_id"],
    ).as_dict()

# ── current_* : Nursing track, Free Talk, track routing ─────────────────────
def _java_string_hash(text: str) -> int:
    """`java.lang.String.hashCode()` — over UTF-16 code units, wrapping at 32 bits."""
    h = 0
    data = text.encode("utf-16-be", "surrogatepass")
    for index in range(0, len(data), 2):
        h = (31 * h + ((data[index] << 8) | data[index + 1])) & 0xFFFFFFFF
    return h


def _java_hash_order(value: Any) -> Any:
    """Re-key dicts into the order a JVM `HashMap<String, _>` iterates them.

    `NursingScorecard.toJson` builds an `org.json.JSONObject`, which on the JVM
    (where the vectors were captured) is HashMap-backed, and the exporter
    recorded keys in that iteration order rather than sorting them. The order is
    a property of the JVM's map, not of the port — on a device the same object
    is insertion-ordered — so the desktop's insertion-ordered dict is permuted
    here to match instead of teaching production code a hash function.

    HashMap iterates buckets in index order; a bucket keeps insertion order
    (no bucket here approaches the 8-entry treeify threshold). The table starts
    at 16 and doubles whenever the size passes 0.75 of capacity.
    """
    if isinstance(value, list):
        return [_java_hash_order(item) for item in value]
    if not isinstance(value, dict):
        return value
    capacity = 16
    while len(value) > capacity * 0.75:
        capacity *= 2

    def bucket(key: str) -> int:
        h = _java_string_hash(key)
        return (h ^ (h >> 16)) & (capacity - 1)

    keys = sorted(value, key=bucket)  # stable: insertion order within a bucket
    return {key: _java_hash_order(value[key]) for key in keys}


def _nursing_card(card: Any) -> Any:
    if card is None:
        return None
    return {
        "id": card.id, "title": card.title, "description": card.description,
        "taskFamily": card.task_family, "difficulty": card.difficulty,
        "assetPath": card.asset_path, "pathways": list(card.pathways),
        "counterpart": card.counterpart, "stationMinutes": card.station_minutes,
    }


def _nursing_parse_pathways(module: Any, args: dict) -> Any:
    return module.parse_pathways(args["raw"])


def _nursing_framework_and_counterpart(module: Any, args: dict) -> Any:
    case = args["case"]
    family = case.get("nursing_task", "")
    counterpart = module.counterpart_of(case)
    return {
        "framework": module.framework_of(case),
        "counterpart": counterpart,
        "rank": module.task_family_rank(family),
        "scoringNote": module.scoring_note(case),
        "rules": module.live_role_play_rules(counterpart, family),
    }


def _nursing_card_from(module: Any, args: dict) -> Any:
    return _nursing_card(module.card_from(args["row"]))


def _nursing_assessment_contract(module: Any, args: dict) -> Any:
    """`args["eval"]` holds the metrics in the JVM HashMap order Kotlin iterated
    them in, and Python's json keeps that order on load — so the port, which
    lists metric keys in the order it is given, reproduces the recorded string."""
    return module.assessment_contract(args["case"], args["eval"])


def _nursing_is_learner_role(module: Any, args: dict) -> Any:
    return module.is_learner_role(args["role"])


def _nursing_analyze(module: Any, args: dict) -> Any:
    result = module.analyze(
        [(role, text) for role, text in args["transcript"]],
        args["family"], args["counterpart"], args.get("urgency", ""),
    )
    return {
        "checks": [
            {"id": c.id, "label": c.label, "passed": c.passed, "detail": c.detail, "tip": c.tip}
            for c in result.checks
        ],
        "jargon": [{"term": j.term, "plain": j.plain, "count": j.count} for j in result.jargon],
        "softeners": dict(result.softeners),
        "learnerWords": result.learner_words,
        "counterpartWords": result.counterpart_words,
        "talkShare": result.talk_share,
    }


def _nursing_scaled(module: Any, args: dict) -> Any:
    return module.oet_scaled_estimate(args["raw"])


def _nursing_grade(module: Any, args: dict) -> Any:
    return module.oet_grade(args["scaled"])


def _nursing_normalize_status(module: Any, args: dict) -> Any:
    return module.normalize_status(args["raw"])


def _nursing_build(module: Any, args: dict) -> Any:
    card = module.build(
        args["case"], args["analysis"], [(role, text) for role, text in args["transcript"]]
    )
    return _java_hash_order(module.to_json(card))


def _nursing_verdict(module: Any, args: dict) -> Any:
    """Kotlin builds one synthetic 0-100 criterion and at most one safety flag."""
    criteria = [module.Criterion("a", "A", float(args["score"]), 100, "")]
    severity = args.get("severity") or ""
    flags = [module.SafetyFlag("Synthetic", severity, "")] if severity else []
    verdict = module.verdict(
        args["framework"], criteria, None, args.get("taskCompletion"), flags, args["learnerWords"]
    )
    return {"level": verdict.level, "headline": verdict.headline}


def _nursing_progress(module: Any, args: dict) -> Any:
    attempts = [
        module.Attempt(row["caseId"], row["createdAt"], row["scorecardJson"])
        for row in args["attempts"]
    ]
    progress = module.progress_by_case(attempts)
    return {
        "progress": {
            case_id: {
                "attempts": p.attempts, "lastLevel": p.last_level,
                "lastOetGrade": p.last_oet_grade, "lastOetScaled": p.last_oet_scaled,
                "bestOetScaled": p.best_oet_scaled, "label": module.progress_label(p),
            }
            for case_id, p in progress.items()
        },
        "recent": module.recent_oet_estimate(attempts),
    }


def _free_talk_is(module: Any, args: dict) -> Any:
    return module.is_free_talk(args["case"])


def _free_talk_prompt(module: Any, args: dict) -> Any:
    return module.build_prompt(args["case"], args["topic"])


def _free_talk_share(module: Any, args: dict) -> Any:
    share = module.compute_talk_share(args["transcript"])
    if share is None:
        return None
    return {
        "learnerWords": share.learner_words, "learnerTurns": share.learner_turns,
        "partnerWords": share.partner_words, "partnerTurns": share.partner_turns,
        "longestLearnerTurnWords": share.longest_learner_turn_words,
        "longPartnerTurns": share.long_partner_turns,
        "learnerShare": share.learner_share,
        "avgLearnerWordsPerTurn": share.avg_learner_words_per_turn,
        "avgPartnerWordsPerTurn": share.avg_partner_words_per_turn,
    }


def _free_talk_note(module: Any, args: dict) -> Any:
    return module.analysis_note(args["case"], args["transcript"])


def _free_talk_guard(module: Any, args: dict) -> Any:
    """One fresh guard per case, fed every recorded partner turn in order."""
    guard = module.BrevityGuard()
    notes = [guard.on_partner_turn(turn) for turn in args["turns"]]
    return {"notes": notes, "nudgesSent": guard.nudges_sent}


def _routing_experience(module: Any, args: dict) -> Any:
    from app import practice_experience

    from_storage = getattr(practice_experience, "from_storage", None)
    if from_storage is None:
        raise NotImplementedError("app.practice_experience has no 'from_storage'")
    return from_storage(args["raw"])


def _routing_domain(module: Any, args: dict) -> Any:
    return module.infer_analysis_domain(mode=args["mode"])


def _routing_is_kmle_session(module: Any, args: dict) -> Any:
    """Korean CPX routing lives in the KMLE port, not in score_domains."""
    try:
        kmle_cpx = importlib.import_module("app.analysis.kmle_cpx")
    except ImportError as exc:
        raise NotImplementedError(f"app.analysis.kmle_cpx is missing: {exc}") from exc
    return kmle_cpx.is_kmle_session(args["mode"], args["analysisDomain"])


# ── current_kmle_* : Korean CPX track ───────────────────────────────────────
def _kmle_capture_common() -> Any:
    """The `common.json` the content vectors were captured against.

    `parsePresentationAndCasePool` read the rubric from disk and recorded only the
    presentation and the index, so its checklist depends on a file that has since
    changed (the ICE lines were rewritten, PPI moved to the exam's 4-level scale).
    The compose vectors of the same capture run recorded that rubric as an
    argument; reading it from there replays the content vectors against the bytes
    Kotlin actually saw instead of against today's `data/`.
    """
    from tests.golden import runner

    return runner.load_module("current_kmle_session")["cases"][0]["args"]["common"]


def _kmle_content(module: Any, args: dict) -> Any:
    presentation = module.parse_presentation(args["presentation"])
    index = module.parse_case_index(args["index"])
    common = module.parse_common(_kmle_capture_common())
    return {
        "id": presentation.id,
        "title": presentation.title,
        "category": presentation.category,
        "doorComplaint": presentation.door_complaint,
        "caseIds": module.case_pool(presentation, index),
        "scoreCaseMustAsk": presentation.score_case_must_ask,
        "checklist": [
            {
                "key": section.key,
                "label": section.label,
                "items": [
                    {
                        "key": ci.key, "text": ci.item.text, "say": ci.item.say,
                        "critical": ci.item.key, "conditional": ci.item.conditional,
                        "tags": list(ci.item.tags),
                    }
                    for ci in section.items
                ],
            }
            for section in module.checklist(common, presentation, 45, "female")
        ],
    }


def _kmle_applies(module: Any, args: dict) -> Any:
    item = module.Item("x", "항목", applies=args["condition"])
    return module.applies(item, args["age"], args["gender"])


def _kmle_compose(module: Any, args: dict) -> Any:
    import json

    result = module.compose_case_json(
        args["base"], args["presentation"], args["common"], args["doorComplaint"], args["speaker"],
    )
    session = module.session_case(result)
    return {
        # JSONObject is HashMap-backed on the JVM used by this exporter.
        # Reproduce its serialized key order without dropping any content.
        "case": _java_hash_order(json.loads(result)),
        "patientPrompt": module.build_patient_prompt(result),
        "doorNote": session.door_note,
        "sessionTitle": module.session_title(
            session.presentation, session.age, session.gender, session.door_complaint,
        ),
    }


def _kmle_status_and_credit(module: Any, args: dict) -> Any:
    status = module.normalize_status(args["raw"])
    return {"status": status, "credit": module.credit(status), "label": module.status_label(status)}


def _kmle_ppi_credit(module: Any, args: dict) -> Any:
    return module.ppi_credit(args["score"])


def _kmle_percent_of(module: Any, args: dict) -> Any:
    return module.percent_of(args["credits"])


def _kmle_build(module: Any, args: dict) -> Any:
    """The card reduced to the fields `cpxCard` exported at capture time.

    The stored strings are what production passes, so the recorded maps go back
    through `to_json` first. Fields the card has gained since (override marks, the
    PPI level name and scale, the scope label, the problem sheet) are not in the
    vector and are pinned by tests/test_kmle_cpx_scorecard.py instead.
    """
    from app.analysis import org_json

    card = module.build(org_json.to_json(args["case"]), org_json.to_json(args["response"]))
    return {
        "presentationTitle": card.presentation_title,
        "doorNote": card.door_note,
        "disclaimer": card.disclaimer,
        "overall": card.overall,
        "locked": card.locked,
        "sections": [
            {
                "key": s.key, "label": s.label, "weight": s.weight, "percent": s.percent,
                "items": [
                    {
                        "key": i.key, "section": i.section, "text": i.text, "say": i.say,
                        "critical": i.critical, "status": i.status, "evidence": i.evidence,
                    }
                    for i in s.items
                ],
            }
            for s in card.sections
        ],
        "ppi": [
            {"id": p.id, "label": p.label, "description": p.description, "score": p.score, "comment": p.comment}
            for p in card.ppi
        ],
        "content": [
            {"id": c.id, "label": c.label, "description": c.description, "rating": c.rating, "comment": c.comment}
            for c in card.content
        ],
        "studentDiagnosis": card.student_diagnosis,
        "actualDiagnosis": card.actual_diagnosis,
        "safetyFlags": [
            {"issue": f.issue, "severity": f.severity, "quote": f.quote} for f in card.safety_flags
        ],
        "summary": card.summary,
        "strengths": list(card.strengths),
        "improvements": list(card.improvements),
        "modelLines": [{"situation": m.situation, "better": m.better} for m in card.model_lines],
        "missedKeyItems": [i.key for i in card.missed_key_items],
    }


def _soap_subjective_arg(fn: str) -> Callable[[Any, dict], Any]:
    """Kotlin records the raw JSON *text* it fed to `JSONObject(...)`.

    The desktop port takes the parsed object, so the vector's string has to be
    loaded back before the call — the alternative, exporting a map, would lose
    the `null`/blank/duplicate-key shapes these cases exist to pin.
    """
    import json as _json

    def call(module: Any, args: dict) -> Any:
        return getattr(module, fn)(_json.loads(args["value"]))

    return call


OVERRIDES: dict[tuple[str, str], Callable[[Any, dict], Any]] = {
    ("soap_subjective_subsections", "format_soap_subjective"):
        _soap_subjective_arg("format_soap_subjective"),
    ("soap_subjective_subsections", "flatten_soap_note"):
        _soap_subjective_arg("flatten_soap_note"),
    ("review_builder", "aggregate_corrections"): _review_targets,
    ("progress_report", "build_progress_report"): _progress_report,
    ("daily_mission", "build_daily_mission"): _daily_mission,
    ("teachback", "build_teachback_case"): _teachback_case,
    ("wrap_up_detector", "should_suggest_wrap_up"): _wrap_up,
    ("commitment_results", "planned_checks"): _planned_checks,
    ("guided_cue_engine", "next_cue"): _next_cue,
    ("session_recovery", "is_recoverable"): _is_recoverable,
    ("encounter_case_search", "encounter_search_score"): _encounter_score,
    ("correction_evidence", "grounded_turn_index"): _grounded_turn_index,
    ("correction_feedback_memory", "record"): _json_blob("record"),
    ("misconception_review", "parse"): _misconception_parse,
    ("misconception_review", "sanitize_evaluation_array"): _misconception_sanitize,
    ("misconception_review", "build_deep_review_prompts"): _deep_review_prompts,
    ("misconception_review", "sanitize_deep_review"): _sanitize_deep_review,
    ("session_reflection", "automatic_prompt_reason"): _reflection_reason,
    ("session_reflection", "record"): _json_blob("record"),
    ("stats_engine", "sorted_for_display"): _sorted_for_display,
    ("stats_engine", "due_str"): _due_str,
    ("stats_engine", "compute_streak"): _compute_streak,
    ("stats_engine", "compute_lifetime_stats"): _lifetime_stats,
    ("stats_engine", "window_stats"): _window_stats,
    ("follow_up_evaluation", "canonical_checklist"): _canonical_checklist,
    ("say_it", "record_attempt"): _say_it_record,
    ("say_it", "priority"): _say_it_priority,
    ("say_it", "add_take"): _say_it_add_take,
    ("say_it", "read_progress"): _sorted_map("read_progress"),
    ("say_it", "read_takes"): _sorted_map("read_takes"),
    ("say_it", "tag_latest"): _sorted_map("tag_latest"),
    ("say_it", "remove_take"): _sorted_map("remove_take"),
    # Both return a transcript blob the mapper rebuilt with org.json.
    ("session_mapper", "to_python_role_transcript_json"): _json_blob(
        "to_python_role_transcript_json"),
    ("session_mapper", "transcript_with_python_roles"): _json_blob(
        "transcript_with_python_roles"),
    ("session_evaluation_mapper", "parsed_history_corrections"): _history_corrections,
    ("session_evaluation_mapper", "to_evaluation_result"): _evaluation_result,
    ("coverage_signals", "learner_source"): _learner_source,
    ("coverage_signals", "merged_with"): _merged_with,
    ("coverage_engine", "rule_for"): _rule_for,
    ("coverage_engine", "rules_for"): _rules_for,
    ("coverage_engine", "evaluate_transcript"): _coverage_evaluate,
    ("coverage_tracker", "replay"): _coverage_replay,
    ("coverage_tracker", "phase_items"): _coverage_phase_items,
    ("follow_up_flow", "derive"): _follow_up_derive,
    ("learner_audio_store", "build_pcm"): _pcm_self_check,
    ("learner_audio_store", "trim_edge_silence"): _trim_edge_silence,
    ("audio_effects", "normalize_for_speech"): _normalize_for_speech,
    ("eval_prompt_builder", "build_eval_prompts"): _build_eval_prompts,
    ("cost_tracker", "compute_gemini_voice_cost"): _gemini_voice_cost_parity,
    ("voice_session_core", "safety_timeline"): _safety_timeline,
    ("voice_session_core", "normalize_openai_realtime_model"):
        _realtime("normalize_openai_realtime_model"),
    ("voice_session_core", "normalize_gemini_live_model"):
        _realtime("normalize_gemini_live_model"),
    ("voice_session_core", "ordered_gemini_live_candidates"):
        _realtime("ordered_gemini_live_candidates"),
    ("voice_session_core", "turn_transcript_buffer"): _turn_transcript_buffer,
    ("voice_session_core", "voice_for_key"): _voice_for_key,
    ("voice_capabilities", "plan_playback_speed"): _speed_plan,
    ("voice_capabilities", "capabilities_for"): _capabilities_for,
    ("voice_capabilities", "pcm16_mic_level"): _mic_level,
    ("mock_voice_script", "prompt_opener"): _mock_script("prompt_opener"),
    ("mock_voice_script", "prompt_rapid_questions"): _mock_script("prompt_rapid_questions"),
    ("mock_voice_script", "survival_script"): _mock_script("survival_script"),
    ("mock_voice_script", "lounge_script"): _mock_script("lounge_script"),
    ("mock_voice_script", "pick_script"): _mock_script("pick_script"),
    ("wsola", "geometry"): _wsola_geometry,
    ("wsola", "speed_snap"): _wsola_snap,
    ("wsola", "stretch"): _wsola_stretch,
    ("wsola", "stretch_then_finish"): _wsola_stretch,
    ("wsola", "streamed"): _wsola_streamed,
    ("audio_environment", "profile_metadata"): _profile_metadata,
    ("audio_environment", "telephone_bandlimit"): _telephone_bandlimit,
    ("audio_environment", "measure_pcm"): _measure_pcm,
    ("audio_environment", "environment_is_passthrough"): _environment_is_passthrough,
    ("gemini_live_usage", "parse_gemini_live_usage"): _gemini_live_usage,
    ("openai_realtime_usage", "parse_openai_realtime_usage"): _openai_realtime_usage,
    ("reconnect_policy", "should_retry"): _reconnect_should_retry,
    ("learning_roadmap", "build_us_clinical_english_roadmap"): _learning_roadmap,
    ("wsola", "trim_flush_padding"): _trim_flush_padding,
    ("phase_tracker", "walk_turns"): _phase_walk,
    ("phase_tracker", "rescue_hint_options"): _phase_hint_options,
    ("voice_session_core", "gender_constraint_for"): _gender_constraint,
    ("voice_session_core", "voices_for"): _voices_for,
    ("cost_pricing", "lookup_voice_model_pricing"): _voice_pricing,
    ("cost_pricing", "lookup_model_pricing"): _model_pricing,
    ("cost_pricing", "compute_voice_cost"): _voice_cost,
    ("cost_pricing", "estimate_gemini_live_cost"): _live_cost,
    ("cost_pricing", "compute_gemini_voice_cost_v2"): _gemini_projection,
    ("open_book_engine", "card_for"): _open_book_card,
    ("open_book_engine", "should_hold_mic"): _open_book_should_hold_mic,
    ("open_book_engine", "level_of"): _open_book_level_of,
    ("open_book_engine", "next_level"): _open_book_next_level,
    ("open_book_engine", "next_closing_level"): _open_book_next_closing,
    ("pronunciation_audio_quality", "analyze"): _analyze_audio_quality,
    ("scene_transition", "type_from_wire"): _scene_type_from_wire,
    ("scene_transition", "outcome_detail"): _scene_outcome_detail,
    ("scene_transition", "tools_declaration"): _scene_tools_declaration,
    ("scene_transition", "parse_tool_call"): _scene_parse_tool_call,
    ("scene_transition", "build_tool_response"): _scene_build_tool_response,
    ("scene_transition", "rejection_reason_for"): _scene_rejection,
    ("scene_transition", "stage_direction_for"): _scene_stage_direction,
    ("scene_transition", "transcript_line_for"): _scene_transcript_line,
    ("scene_transition", "scene_recap_for"): _scene_recap,
    ("scene_transition", "compress_seed_turns"): _scene_compress,
    ("scene_transition", "gate_replay"): _scene_gate_replay,
    ("scene_transition_catalog", "scripted_random"): _scene_scripted_random,
    ("scene_transition_catalog", "shuffled"): _scene_shuffled,
    ("scene_transition_catalog", "menu_for"): _scene_menu_for,
    ("scene_transition_catalog", "prompt_block_for"): _scene_prompt_block,
    ("scene_transition_catalog", "errand_facts"): _scene_errand_facts,
    ("scene_transition_catalog", "fill_slots"): _scene_fill_slots,
    ("everyday_phrasebook", "parse_bank"): _phrasebook_parse_bank,
    ("everyday_phrasebook", "scene_expressions"): _phrasebook_scene,
    ("everyday_phrasebook", "spread_across_categories"): _phrasebook_spread,
    ("everyday_phrasebook", "card_for"): _phrasebook_card,
    ("everyday_phrasebook", "preview"): _phrasebook_preview,
    ("everyday_phrasebook", "mark_previewed"): _phrasebook_mark_previewed,
    ("everyday_phrasebook", "with_session_snapshot"): _phrasebook_snapshot_write,
    ("everyday_phrasebook", "with_session_usage"): _phrasebook_usage,
    ("everyday_phrasebook", "session_snapshot"): _phrasebook_snapshot_read,
    ("everyday_phrasebook", "aids_from_case_json"): _phrasebook_aids,
    ("everyday_phrasebook", "rules_for"): _phrasebook_rules,
    ("everyday_phrasebook", "should_hold_mic"): _phrasebook_mic,
    ("everyday_phrasebook", "level_of"): _phrasebook_level_of,
    ("everyday_phrasebook", "next_level"): _phrasebook_next_level,
    ("everyday_phrasebook", "register_of"): _phrasebook_register_of,
    ("my_phrasebook", "read"): _my_phrasebook_read,
    ("my_phrasebook", "write"): _my_phrasebook_write,
    ("my_phrasebook", "add"): _my_phrasebook_add,
    ("my_phrasebook", "remove"): _my_phrasebook_remove,
    ("my_phrasebook", "contains"): _my_phrasebook_contains,
    ("my_phrasebook", "as_category"): _my_phrasebook_as_category,
    ("open_book", "mic_policy_of"): _open_book_policy_of,
    ("pronunciation_progress_tracker", "append"): _pron_progress_append,
    ("pronunciation_progress_tracker", "summarize"): _pron_progress_summarize,
    ("pronunciation_drill_builder", "minimal_pair_of"): _pron_minimal_pair,
    ("pronunciation_drill_builder", "build"): _pron_build_drill,
    ("api_error", "user_message"): _api_user_message,
    ("api_error", "user_message_http"): _api_user_message_http,
    ("api_error", "is_quota_http"): _api_is_quota_http,
    ("api_error", "is_temporary_http"): _api_is_temporary_http,
    ("api_error", "is_temporary"): _api_is_temporary,
    ("api_error", "all_models_unavailable"): _api_all_models_unavailable,
    ("gemini_service", "containerize_inline_audio"): _gemini_containerize,
    ("gemini_service", "is_wav"): _gemini_is_wav,
    ("gemini_service", "unwrap_wav"): _gemini_unwrap_wav,
    ("gemini_service", "parse_usage_metadata"): _gemini_parse_usage,
    ("gemini_service", "model_chain"): _gemini_model_chain,
    ("gemini_service", "with_gemini_model_fallback"): _gemini_fallback_walk,
    ("gemini_analysis_walk", "evaluate_prompts_with_usage"): _gemini_analysis_walk,
    ("azure_speech", "assessment_config"): _azure_assessment_config,
    ("azure_speech", "parse_blind_response"): _azure_blind,
    ("azure_speech", "parse_pronunciation_response"): _azure_pronunciation,
    ("models_fetcher", "verify_and_fetch_models"): _models_verify,
    ("claude_service", "build_payload"): _claude_build_payload,
    ("pronunciation_lab_text", "schema"): _pron_schema,
    ("pronunciation_lab_prompts", "build_blind_prompt"): _pron_blind_prompt,
    ("pronunciation_lab_prompts", "build_batch_prompt"): _pron_batch_prompt,
    ("pronunciation_lab_prompts", "build_azure_text_coaching_prompt"): _pron_azure_prompt,
    ("pronunciation_lab_parsing", "batch_sources"): _pron_batch_sources,
    ("pronunciation_lab_parsing", "parse_blind_response"): _pron_parse_blind,
    ("pronunciation_lab_parsing", "parse_batch_response"): _pron_parse_batch,
    ("pronunciation_lab_parsing", "rank_corrections"): _pron_rank,
    ("pronunciation_lab_parsing", "acoustic_metrics"): _pron_metrics,
    ("pronunciation_lab_azure", "corrections_from_azure_evidence"): _pron_azure_evidence,
    ("speaking_judge_parsing", "parse_blind_observation"): _speaking_blind,
    ("speaking_judge_parsing", "parse_judgment"): _speaking_judgment,
    ("speaking_judge_parsing", "audio_caps"): _speaking_caps,
    ("speaking_judge_prompts", "build_blind_prompt"): _speaking_blind_prompt,
    ("redo_transfer", "select_redo_targets"): _redo_targets,
    ("redo_transfer", "select_redo_targets_default"): _redo_targets_default,
    ("redo_transfer", "build_transfer_prompt"): _transfer_prompt,
    ("current_nursing_track", "parsePathways"): _nursing_parse_pathways,
    ("current_nursing_track", "frameworkAndCounterpart"): _nursing_framework_and_counterpart,
    ("current_nursing_track", "cardFrom"): _nursing_card_from,
    ("current_nursing_content", "assessmentContract"): _nursing_assessment_contract,
    ("current_nursing_signals", "isLearnerRole"): _nursing_is_learner_role,
    ("current_nursing_signals", "analyze"): _nursing_analyze,
    ("current_nursing_scorecard", "oetScaledEstimate"): _nursing_scaled,
    ("current_nursing_scorecard", "oetGrade"): _nursing_grade,
    ("current_nursing_scorecard", "normalizeStatus"): _nursing_normalize_status,
    ("current_nursing_scorecard", "build"): _nursing_build,
    ("current_nursing_verdict", "verdict"): _nursing_verdict,
    ("current_nursing_progress", "progressByCaseAndRecentEstimate"): _nursing_progress,
    ("current_free_talk", "isFreeTalk"): _free_talk_is,
    ("current_free_talk", "buildPrompt"): _free_talk_prompt,
    ("current_free_talk", "computeTalkShare"): _free_talk_share,
    ("current_free_talk", "analysisNote"): _free_talk_note,
    ("current_free_talk_guard", "BrevityGuard.onPartnerTurn"): _free_talk_guard,
    ("current_track_routing", "PracticeExperience.fromStorage"): _routing_experience,
    ("current_track_routing", "inferAnalysisDomain"): _routing_domain,
    ("current_track_routing", "isKmleSession"): _routing_is_kmle_session,
    ("current_kmle_content", "parsePresentationAndCasePool"): _kmle_content,
    ("current_kmle_patient", "applies"): _kmle_applies,
    ("current_kmle_session", "composeCaseAndPatientPrompt"): _kmle_compose,
    ("current_kmle_scorecard", "normalizeStatusAndCredit"): _kmle_status_and_credit,
    ("current_kmle_scorecard", "ppiCredit"): _kmle_ppi_credit,
    ("current_kmle_scorecard", "percentOf"): _kmle_percent_of,
    ("current_kmle_scorecard", "build"): _kmle_build,
}


def dispatch_for(module: str) -> Callable[[str, dict], Any]:
    target_module = importlib.import_module(MODULES[module])

    def dispatch(fn: str, args: dict) -> Any:
        override = OVERRIDES.get((module, fn))
        if override is not None:
            return override(target_module, args)
        func = getattr(target_module, fn, None)
        if func is None:
            raise NotImplementedError(
                f"{MODULES[module]} has no '{fn}'; the desktop port is missing"
            )
        return func(**args)

    return dispatch
