"""Rebuild a session's feedback report from what the session itself stored.

Port of Android's `ui/SessionEvaluationMapper.kt` — ledger LOG-27.

History used to render a past session by re-parsing ``raw_claude_response``, the
provider's own reply blob. Sessions that never kept one — analysed under a
different backend, recovered after a crash, saved before that column existed —
had no report at all. This reconstructs the same report from the entity's own
columns instead, and *recomputes* the deterministic, transcript-derived metrics
(fluency, intelligibility, the reliability badge, misconception review) rather
than fishing them back out of a blob only some rows kept.

The result is a plain dict, not a class: the desktop's FeedbackWindow reads an
analysis dict, and inventing a value object here would only add a translation
step at every call site. :class:`SrsCorrection` *is* a class, because its
constructor is where a correction's normalization and its two validity rules
live, and those rules decide which stored items History replays at all.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable, Mapping

from app.analysis import fluency_metrics, follow_up_evaluation, intelligibility
from app.analysis import misconception_review, scoring_calibration
from app.analysis.session_mapper import _get, transcript_with_python_roles

_TAG_RE = re.compile(r"<[^>]*>")

_EXPLANATION_LIMIT = 500
_L1_HYPOTHESIS_LIMIT = 240
_CHECKLIST_LIMIT = 100
_RELIABILITY_LEVELS = ("HIGH", "MEDIUM", "LOW")


class SrsCorrection:
    """One grounded correction, normalized at construction.

    Raises :class:`ValueError` for the two things that are not corrections: a
    blank side, and an "correction" whose target only differs by case. Callers
    parsing stored JSON catch it and skip the item rather than replaying noise.
    """

    __slots__ = (
        "original", "corrected", "explanation", "category", "turn_index",
        "confidence", "feedback_type", "l1_hypothesis", "evidence_source",
        "pattern_id", "audio_start_ms", "audio_end_ms",
    )

    def __init__(
        self,
        original: str,
        corrected: str,
        explanation: str = "",
        category: str = "other",
        turn_index: int | None = None,
        confidence: float = 1.0,
        feedback_type: str = "error",
        l1_hypothesis: str = "",
        evidence_source: str = "transcript",
        pattern_id: str = "",
        audio_start_ms: int | None = None,
        audio_end_ms: int | None = None,
    ) -> None:
        self.original = (original or "").strip()
        self.corrected = (corrected or "").strip()
        self.explanation = _TAG_RE.sub("", explanation or "")[:_EXPLANATION_LIMIT]
        self.category = category
        # Indexes into the session transcript, for corrections that came from a
        # specific spoken turn. Excluded from equality so dedup stays text-based.
        self.turn_index = turn_index
        self.confidence = _clamp(confidence, 0.0, 1.0, on_non_finite=0.0)
        self.feedback_type = feedback_type
        self.l1_hypothesis = _TAG_RE.sub("", l1_hypothesis or "").strip()[:_L1_HYPOTHESIS_LIMIT]
        self.evidence_source = evidence_source
        self.pattern_id = pattern_id
        self.audio_start_ms = audio_start_ms
        self.audio_end_ms = audio_end_ms

        if not self.original or not self.corrected:
            raise ValueError("Original and target text cannot be empty")
        if self.original.lower() == self.corrected.lower():
            raise ValueError("Original and target text must not be identical")

    def as_dict(self) -> dict[str, Any]:
        return {
            "original": self.original,
            "corrected": self.corrected,
            "explanation": self.explanation,
            "category": self.category,
            "turn_index": self.turn_index,
            "confidence": self.confidence,
            "feedback_type": self.feedback_type,
            "l1_hypothesis": self.l1_hypothesis,
            "evidence_source": self.evidence_source,
            "pattern_id": self.pattern_id,
        }

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SrsCorrection):
            return NotImplemented
        return (self.original, self.corrected) == (other.original, other.corrected)

    def __hash__(self) -> int:
        return hash((self.original, self.corrected))

    def __repr__(self) -> str:
        return f"SrsCorrection({self.original!r} -> {self.corrected!r})"


def _clamp(value: Any, low: float, high: float, on_non_finite: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return on_non_finite
    if number != number or number in (float("inf"), float("-inf")):
        return on_non_finite
    return max(low, min(high, number))


def _loads(raw: Any, fallback: Any) -> Any:
    if not isinstance(raw, str) or not raw.strip():
        return fallback
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return fallback


def _opt_string(value: Any) -> str:
    """org.json's optString: absent or null reads as the empty string."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def parsed_history_corrections(session: Any) -> list[dict[str, Any]]:
    """The corrections this session stored, each with the decision it ended on.

    History has no interactive accept/reject flow — it only replays what already
    happened during the session, so the decision is read back rather than asked
    for again.
    """
    records: list[dict[str, Any]] = []
    items = _loads(_get(session, "corrections"), [])
    if not isinstance(items, list):
        return records

    for item in items:
        if not isinstance(item, Mapping):
            continue
        original = _opt_string(item.get("original")).strip()
        corrected = _opt_string(item.get("corrected")).strip()
        if not original or not corrected or original.lower() == corrected.lower():
            continue

        raw_index = item.get("turn_index")
        turn_index = None
        if isinstance(raw_index, (int, float)) and not isinstance(raw_index, bool):
            turn_index = int(raw_index) if int(raw_index) >= 0 else None

        raw_l1 = item.get("l1_hypothesis")
        l1_hypothesis = "" if raw_l1 is None else _opt_string(raw_l1).strip()

        try:
            correction = SrsCorrection(
                original=original,
                corrected=corrected,
                explanation=_opt_string(item.get("explanation")),
                category=_opt_string(item.get("category")) or "other",
                turn_index=turn_index,
                confidence=_optional_double(item.get("confidence"), 1.0),
                feedback_type=_opt_string(item.get("feedback_type")) or "error",
                l1_hypothesis=l1_hypothesis,
                evidence_source=_opt_string(item.get("evidence_source")) or "transcript",
                pattern_id=_opt_string(item.get("pattern_id")),
            )
        except ValueError:
            continue

        prediction = item.get("learner_prediction")
        records.append({
            "correction": correction,
            "decision": _opt_string(item.get("decision")) or "pending",
            "learner_prediction": None if prediction is None else _opt_string(prediction),
        })
    return records


def _optional_double(value: Any, fallback: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    return float(value)


def to_evaluation_result(session: Any) -> dict[str, Any]:
    """Reconstruct the report FeedbackWindow renders, from stored columns alone."""
    from app.analysis.score_domains import is_everyday_domain

    # The evaluation response records *why* feedback was unavailable. Preserve it
    # so a real session with no analysis key is not presented as the scripted demo.
    evaluation_metadata = _loads(_get(session, "raw_eval_json"), None)
    if not isinstance(evaluation_metadata, Mapping):
        evaluation_metadata = None

    voice_backend = (_get(session, "voice_backend") or "").lower()
    backend_is_demo = voice_backend in ("demo", "mock")
    evaluation_locked = bool(evaluation_metadata and evaluation_metadata.get("_locked") is True)
    if evaluation_metadata is not None and isinstance(evaluation_metadata.get("_demo"), bool):
        is_typed_demo = evaluation_metadata["_demo"]
    else:
        is_typed_demo = backend_is_demo

    history_records = parsed_history_corrections(session)
    corrections = [record["correction"] for record in history_records]

    checklist_checked: list[tuple[str, bool]] = []
    checklist_maps: list[dict[str, Any]] = []
    stored_checklist = _loads(_get(session, "checklist_results"), None)
    if isinstance(stored_checklist, list):
        for item in stored_checklist:
            if not isinstance(item, Mapping):
                continue
            passed = bool(item["passed"]) if "passed" in item else bool(item.get("elicited"))
            checklist_checked.append((_opt_string(item.get("item")), passed))
            checklist_maps.append(dict(item))
    else:
        # Leave both empty — the checklist tab renders its own "no checklist" state.
        stored_checklist = None

    everyday = is_everyday_domain(_get(session, "analysis_domain"))
    python_transcript_json = transcript_with_python_roles(session)
    transcript_maps = _transcript_maps(python_transcript_json)

    duration_seconds = _number(_get(session, "duration_seconds"), 0.0)
    metrics = fluency_metrics.compute_fluency_metrics(transcript_maps) or None
    if metrics:
        metrics = fluency_metrics.add_wpm(metrics, duration_seconds)

    misconception_transcript = [
        ("doctor" if (turn.get("role") or "").lower() in ("user", "learner", "doctor") else "patient",
         turn.get("text") or "")
        for turn in transcript_maps
    ]
    if everyday:
        misconception_json = "[]"
    else:
        raw_findings = (evaluation_metadata or {}).get("misconception_review")
        findings = misconception_review.sanitize_evaluation_array(
            raw_findings if isinstance(raw_findings, list) else None,
            misconception_transcript,
        )
        misconception_json = json.dumps(findings, ensure_ascii=False)

    intelligibility_metrics = intelligibility.compute_intelligibility_metrics(
        transcript_maps, mode="everyday" if everyday else "clinical"
    ) or None

    case_data = _loads(_get(session, "raw_case_json"), {})
    if not isinstance(case_data, Mapping):
        case_data = {}

    reliability_badge = _stored_reliability_badge(session) or _recomputed_reliability_badge(
        session, everyday, checklist_maps, transcript_maps, case_data
    )

    follow_up_json = _follow_up_feedback_json(session, case_data, stored_checklist)

    raw_corrections = _get(session, "corrections") or "[]"
    if not isinstance(_loads(raw_corrections, None), list):
        raw_corrections = "[]"

    # Rebuilt, not stored: the same inputs the live finish used, so History shows
    # the same nursing card. "{}" for every non-nursing (and every everyday) row.
    if everyday:
        nursing_scorecard_json = "{}"
    else:
        from app.analysis import nursing_scorecard
        nursing_scorecard_json = nursing_scorecard.build_json(
            case_data,
            nursing_scorecard.stored_analysis(session),
            [(str(turn.get("role") or ""), str(turn.get("text") or ""))
             for turn in transcript_maps],
        )

    return {
        "grammar_score": _clamp(_get(session, "grammar_score"), 0.0, 100.0, 0.0),
        "medical_accuracy": _clamp(_get(session, "medical_accuracy_score"), 0.0, 100.0, 0.0),
        "clinical_reasoning": _clamp(_get(session, "clinical_reasoning_score"), 0.0, 100.0, 0.0),
        "professionalism": _clamp(_get(session, "professionalism_score"), 0.0, 100.0, 0.0),
        "fluency_score": _clamp(_get(session, "fluency_score"), 0.0, 100.0, 0.0),
        "summary_feedback": _strip_table_rows(_get(session, "summary_feedback") or ""),
        "soap_note": (_get(session, "soap_note") or "").strip(),
        "corrections": corrections,
        "raw_corrections_json": raw_corrections,
        "word_count": max(0, _int(_get(session, "user_word_count"))),
        "wpm": _finite_at_least_zero(_get(session, "words_per_minute")),
        "filler_rate": 0.0,
        "checklist_checked": _dedupe_checklist(checklist_checked),
        "reliability": _reliability_label(reliability_badge, _int(_get(session, "user_word_count"))),
        "analysis_domain": _get(session, "analysis_domain") or "clinical",
        "case_name": _scrub_path(_get(session, "case_name") or ""),
        "evaluation_locked": evaluation_locked,
        "is_typed_demo": is_typed_demo,
        "checklist_results_json": _get(session, "checklist_results") or "[]",
        "history_completeness": _clamp(_get(session, "history_completeness"), 0.0, 1.0, 0.0),
        "ice_elicited": _int(_get(session, "ice_elicited")) != 0,
        "empathy_markers_json": _get(session, "empathy_markers_found") or "[]",
        "anki_cards_json": _get(session, "anki_cards") or "[]",
        "shadowing_items_json": "[]",
        "commitment_results_json": "[]",
        "reference_soap": _get(session, "reference_soap") or "",
        "fluency_metrics": metrics,
        "intelligibility": intelligibility_metrics,
        "reliability_badge": reliability_badge,
        "follow_up_feedback_json": follow_up_json,
        "misconception_review_json": misconception_json,
        "nursing_scorecard_json": nursing_scorecard_json,
    }


def to_analysis_dict(session: Any) -> dict[str, Any]:
    """The reconstruction, in the shape FeedbackWindow reads.

    Desktop-only, and deliberately so: Android's FeedbackScreen consumes the
    `EvaluationResult` value object directly, while the desktop window reads the
    provider's own analysis dict. Rather than teach that window a second shape,
    the reconstruction is projected back into the one it already knows — which is
    also the shape `docx_exporter` and the Anki exporter take.

    Scores come back on the 0-10 rubric scale here, because that is what
    `overall_scores` has always meant to its readers; storage is 0-100 (LOG-32).
    """
    from app.analysis.score_scale import to_ten

    result = to_evaluation_result(session)
    everyday = result["analysis_domain"] == "everyday"
    if everyday:
        scores = {
            "naturalness": to_ten(result["grammar_score"]),
            "interaction": to_ten(result["medical_accuracy"]),
            "comprehension_repair": to_ten(result["clinical_reasoning"]),
            "fluency": to_ten(result["fluency_score"]),
        }
    else:
        scores = {
            "grammar": to_ten(result["grammar_score"]),
            "medical_accuracy": to_ten(result["medical_accuracy"]),
            "clinical_reasoning": to_ten(result["clinical_reasoning"]),
            "professionalism": to_ten(result["professionalism"]),
            "fluency": to_ten(result["fluency_score"]),
        }

    return {
        "overall_scores": scores,
        "summary_feedback": result["summary_feedback"],
        "soap_note": result["soap_note"],
        "corrections": [c.as_dict() for c in result["corrections"]],
        "checklist_results": _loads(result["checklist_results_json"], []),
        "anki_cards": _loads(result["anki_cards_json"], []),
        "empathy_markers_found": _loads(result["empathy_markers_json"], []),
        "shadowing_items": [],
        "commitment_results": [],
        "fluency_metrics": result["fluency_metrics"],
        "intelligibility": result["intelligibility"],
        "score_reliability": result["reliability_badge"],
        "misconception_review": _loads(result["misconception_review_json"], []),
        "follow_up_feedback": _loads(result["follow_up_feedback_json"], {}),
        # {} unless this was a nursing session; see nursing_scorecard.to_json.
        "nursing_scorecard": _loads(result["nursing_scorecard_json"], {}),
        "history_completeness": result["history_completeness"],
        "ice_elicited": result["ice_elicited"],
        "reference_soap": result["reference_soap"],
        "_locked": result["evaluation_locked"],
        "_demo": result["is_typed_demo"],
        "_reconstructed": True,
    }


def _transcript_maps(transcript_json: str) -> list[dict[str, Any]]:
    turns = _loads(transcript_json, [])
    if not isinstance(turns, list):
        return []
    return [
        {"role": _opt_string(turn.get("role")), "text": _opt_string(turn.get("text"))}
        for turn in turns
        if isinstance(turn, Mapping)
    ]


def _stored_reliability_badge(session: Any) -> dict[str, Any] | None:
    """The badge saved at analysis time, but only if it is the complete one."""
    stored = _loads(_get(session, "raw_claude_response"), None)
    if not isinstance(stored, Mapping):
        return None
    badge = stored.get("score_reliability")
    if not isinstance(badge, Mapping):
        return None
    if "user_word_count" not in badge or "evidence_rate" not in badge:
        return None
    return dict(badge)


def _recomputed_reliability_badge(
    session: Any,
    everyday: bool,
    checklist_maps: list[dict[str, Any]],
    transcript_maps: list[dict[str, Any]],
    case_data: Mapping[str, Any],
) -> dict[str, Any] | None:
    # Scores are stored 0-100 (ledger LOG-32) but buildScoreReliability reads the
    # 0-10 rubric scale, so they are divided here exactly as Android divides them.
    grammar = _number(_get(session, "grammar_score"), 0.0) / 10.0
    medical = _number(_get(session, "medical_accuracy_score"), 0.0) / 10.0
    reasoning = _number(_get(session, "clinical_reasoning_score"), 0.0) / 10.0
    professionalism = _number(_get(session, "professionalism_score"), 0.0) / 10.0
    fluency = _number(_get(session, "fluency_score"), 0.0) / 10.0

    if everyday:
        overall = {
            "naturalness_score": grammar,
            "interaction_score": medical,
            "comprehension_repair_score": reasoning,
            "fluency_score": fluency,
        }
    else:
        overall = {
            "grammar_score": grammar,
            "medical_accuracy_score": medical,
            "clinical_reasoning_score": reasoning,
            "professionalism_score": professionalism,
            "fluency_score": fluency,
        }

    try:
        return scoring_calibration.build_score_reliability(
            analysis={"overall_scores": overall, "checklist_results": checklist_maps},
            transcript=transcript_maps,
            eval_data=None,
            case_data=dict(case_data),
        )
    except Exception:
        return None


def _follow_up_feedback_json(
    session: Any, case_data: Mapping[str, Any], stored_checklist: Any
) -> str:
    """Completeness and shared plan for a return visit; ``{}`` for every other mode."""
    is_follow_up = (
        _get(session, "mode") == "follow_up"
        or case_data.get("encounter_type") == "follow_up"
    )
    if not is_follow_up:
        return "{}"

    raw_eval = _get(session, "raw_eval_json") or ""
    clean = raw_eval.replace("```json", "").replace("```", "").strip()
    root = _loads(clean, {})
    if not isinstance(root, Mapping):
        root = {}

    checklist = stored_checklist if isinstance(stored_checklist, list) else None
    completeness = follow_up_evaluation.completeness(checklist)
    if completeness is None:
        completeness = follow_up_evaluation.bounded_legacy_completeness(
            root.get("follow_up_completeness")
        )

    shared_plan = root.get("shared_plan")
    return json.dumps({
        "is_follow_up": True,
        "follow_up_completeness": completeness,
        "shared_plan": shared_plan if isinstance(shared_plan, Mapping) else {},
    }, ensure_ascii=False)


def _strip_table_rows(summary: str) -> str:
    """Drop markdown table rows — the window renders prose, not a grid."""
    return "\n".join(
        line for line in summary.splitlines()
        if not (line.strip().startswith("|") and line.find("|", 1) != -1)
    )


def _dedupe_checklist(items: Iterable[tuple[str, bool]]) -> list[tuple[str, bool]]:
    """One row per item; an item passes if any of its entries did."""
    merged: dict[str, bool] = {}
    for name, passed in items:
        merged[name] = merged.get(name, False) or passed
    return list(merged.items())[:_CHECKLIST_LIMIT]


def _reliability_label(badge: Mapping[str, Any] | None, word_count: int) -> str:
    label = str((badge or {}).get("confidence") or "").upper()
    if label not in _RELIABILITY_LEVELS:
        return "MEDIUM"
    # 50 words is the boundary the badge itself calls thin evidence; calling that
    # LOW as well would read as a verdict on the learner rather than on the data.
    if word_count == 50 and label == "LOW":
        return "MEDIUM"
    return label


def _scrub_path(name: str) -> str:
    return name.replace("..", "").replace("/", "").replace("\\", "")


def _number(value: Any, fallback: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    return float(value)


def _int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return int(value)


def _finite_at_least_zero(value: Any) -> float:
    number = _number(value, 0.0)
    if number != number or number in (float("inf"), float("-inf")):
        return 0.0
    return max(0.0, number)
