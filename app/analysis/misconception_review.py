"""LOG-08 — clinical misconceptions, kept separate from language errors.

Port of Android `analysis/MisconceptionReview.kt`.

The first scoring call *proposes* findings; this module is the evidence gate that
decides which survive. A finding is dropped unless it quotes the learner verbatim
from a learner turn, carries a known classification/severity/verdict, names a
concrete correct concept, and clears the confidence floor. Everything else is an
unsupported assertion about the learner's clinical reasoning, which is the most
damaging kind of feedback to get wrong.

A second, teaching-only LLM call happens only when the learner asks for a deeper
explanation — `build_deep_review_prompts` grounds that call in the case's curated
`clinical_knowledge` and, when there is none, says so in the prompt rather than
letting the model improvise.
"""
from __future__ import annotations

import json
import math
import re
from typing import Any

from app.analysis.kotlin_text import trim_indent

MIN_CONFIDENCE = 0.80

_CLASSIFICATIONS = {
    "incorrect_claim", "faulty_reasoning", "unsafe_recommendation",
    "overgeneralization", "terminology_confusion",
}
_SEVERITIES = {"low", "moderate", "high", "critical"}
_VERDICTS = {"incorrect_for_this_case", "misleading", "unsafe"}
_SCORE_KEYS = {"medical_accuracy", "clinical_reasoning"}
_LEARNER_ROLES = {"doctor", "user", "learner"}

_GROUNDING_CASE_KEYS = (
    "chief_complaint", "hpi_details", "pmh", "medications", "social_hx",
    "reference_soap", "learning_objectives", "teaching",
)

_FALLBACK_WARNING = (
    "No curated clinical_knowledge is available. Be conservative and explicitly state uncertainty."
)

_SYSTEM_PROMPT_TEMPLATE = (
    "\n"
    "            You are a careful clinical educator repairing one misconception already identified in a\n"
    "            simulated-patient transcript. You are teaching, not rescoring the encounter and not giving\n"
    "            personal medical advice. Ground every statement in the supplied case knowledge. If curated\n"
    "            clinical_knowledge is absent or the fallback case details do not support a detail, omit it or\n"
    "            state the uncertainty. Do not invent citations, quotations, doses, contraindications, or patient\n"
    "            facts. Explain in the learner's requested language where practical, while preserving standard\n"
    "            English medical terms that help clinical-English learning.\n"
    "\n"
    "            Return ONLY valid JSON with this exact schema:\n"
    "            {\n"
    '              "explanation": "clear explanation of the misconception",\n'
    '              "patient_specific_reasoning": ["how a supplied clue changes the reasoning"],\n'
    '              "general_rule": "portable rule for the next patient",\n'
    '              "boundaries_and_exceptions": ["when the rule may not apply or needs senior/local guidance"],\n'
    '              "memory_hook": "short memorable contrast",\n'
    '              "check_question": "one retrieval question",\n'
    '              "check_answer": "brief answer",\n'
    '              "uncertainty_note": "what could not be established from supplied ground truth, or empty string"\n'
    "            }\n"
    "        "
)

_USER_PROMPT_TEMPLATE = (
    "\n"
    "            LEARNER LANGUAGE: $nativeLanguage\n"
    "\n"
    "            CONFIRMED, TRANSCRIPT-GROUNDED FINDING:\n"
    "            $findingJson\n"
    "\n"
    "            CASE KNOWLEDGE $curatedLabel:\n"
    "            $grounding\n"
    "\n"
    "            Produce the focused concept-repair JSON now. Do not repeat numeric scores.\n"
    "        "
)


def _text(value: Any) -> str:
    """`JSONObject.optString(key)` — missing or non-string reads as ""."""
    return value if isinstance(value, str) else ""


def _opt_number(value: Any) -> float | None:
    """`JSONObject.optInt/optDouble` coercion: numbers, and numeric strings, only.

    org.json parses a numeric string rather than falling back, so `"3"` reaches the
    gates as a real turn index. Booleans are excluded — Python's bool is an int
    subclass, and letting `true` read as turn 1 would attach a finding to a turn
    nobody named.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _string_array(value: Any, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for entry in value[:limit]:
        text = _text(entry).strip()
        if text:
            out.append(text[:1000])
    return out


def _contains_exact_quote(turn: str, quote: str) -> bool:
    def normalize(value: str) -> str:
        return re.sub(r"\s+", " ", value).strip().lower()

    return normalize(quote) in normalize(turn)


def finding_key(turn_index: int, learner_claim: str) -> str:
    return f"{turn_index}:{learner_claim.lower().strip()}"


def parse(
    raw: list[Any] | None,
    transcript: list[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Keep only findings that survive every evidence gate, in input order.

    When `transcript` is supplied the quote must appear verbatim in the learner
    turn the finding names — that check is what stops the model from attributing a
    claim to the wrong turn or inventing one outright. Callers that have already
    validated grounding (re-reading a stored result) pass None.
    """
    if raw is None:
        return []
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        raw_turn = _opt_number(item.get("turn_index"))
        turn_index = int(raw_turn) if raw_turn is not None and math.isfinite(raw_turn) else -1
        claim = _text(item.get("learner_claim")).strip()
        raw_confidence = _opt_number(item.get("confidence"))
        confidence = raw_confidence if raw_confidence is not None else 0.0
        if turn_index < 0 or not claim:
            continue
        if not math.isfinite(confidence) or confidence < MIN_CONFIDENCE:
            continue

        if transcript is not None:
            if turn_index >= len(transcript):
                continue
            role, text = transcript[turn_index]
            if role.strip().lower() not in _LEARNER_ROLES:
                continue
            if not _contains_exact_quote(text, claim):
                continue

        classification = _text(item.get("classification")).lower()
        severity = _text(item.get("severity")).lower()
        verdict = _text(item.get("verdict")).lower()
        if (
            classification not in _CLASSIFICATIONS
            or severity not in _SEVERITIES
            or verdict not in _VERDICTS
        ):
            continue

        correct_concept = _text(item.get("correct_concept")).strip()
        if not correct_concept:
            continue

        why = _string_array(item.get("why_in_this_patient"), 4)
        score_impact_raw = [s.lower() for s in _string_array(item.get("score_impact"), 2)]
        score_impact: list[str] = []
        for entry in score_impact_raw:
            if entry in _SCORE_KEYS and entry not in score_impact:
                score_impact.append(entry)
        if not score_impact:
            continue

        deep_review = item.get("deep_review")
        finding = {
            "turn_index": turn_index,
            "learner_claim": claim[:500],
            "classification": classification,
            "topic": _text(item.get("topic")).strip()[:100],
            "severity": severity,
            "verdict": verdict,
            "correct_concept": correct_concept[:1000],
            "why_in_this_patient": why,
            "reasoning_repair": _text(item.get("reasoning_repair")).strip()[:1000],
            "score_impact": score_impact,
            "confidence": min(1.0, max(MIN_CONFIDENCE, confidence)),
        }
        if isinstance(deep_review, dict):
            finding["deep_review"] = deep_review

        key = finding_key(finding["turn_index"], finding["learner_claim"])
        if key in seen:
            continue
        seen.add(key)
        results.append(finding)
    return results


def sanitize_evaluation_array(
    raw: list[Any] | None,
    transcript: list[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """At most five findings — a longer list stops being review and becomes noise."""
    return parse(raw, transcript)[:5]


def parse_json(raw_json: str) -> list[dict[str, Any]]:
    try:
        decoded = json.loads(raw_json if raw_json.strip() else "[]")
    except (ValueError, TypeError):
        return []
    if not isinstance(decoded, list):
        return []
    return parse(decoded, None)


def build_grounding(case_data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Return the knowledge block for the teaching prompt and whether it is curated.

    Without curated `clinical_knowledge` the prompt carries the raw case fields
    *and* an explicit warning, so the model is told its ground truth is thin rather
    than being left to fill the gap.
    """
    curated = case_data.get("clinical_knowledge")
    if isinstance(curated, dict):
        return curated, True
    selected = {key: case_data[key] for key in _GROUNDING_CASE_KEYS if key in case_data}
    return {"fallback_case_details": selected, "fallback_warning": _FALLBACK_WARNING}, False


def build_deep_review_prompts(
    finding_json: str,
    case_json: str,
    native_language: str,
) -> tuple[str, str]:
    """(system, user) prompt pair for the optional second, teaching-only call."""
    try:
        case_root = json.loads(case_json if case_json.strip() else "{}")
    except (ValueError, TypeError):
        case_root = {}
    if not isinstance(case_root, dict):
        case_root = {}

    grounding, curated = build_grounding(case_root)
    system = trim_indent(_SYSTEM_PROMPT_TEMPLATE)
    user = trim_indent(
        _USER_PROMPT_TEMPLATE
        .replace("$nativeLanguage", native_language)
        .replace("$findingJson", finding_json)
        .replace("$curatedLabel", "(CURATED)" if curated else "(FALLBACK; NOT CURATED)")
        .replace("$grounding", json.dumps(grounding, indent=2, ensure_ascii=False))
    )
    return system, user


def sanitize_deep_review(raw: str) -> dict[str, Any]:
    """Validate and clip the teaching response. Raises ValueError when incomplete.

    The four required fields are what make the block teachable at all; a partial
    response is rejected rather than shown, because a review missing its rule or
    its check question reads as authoritative while teaching nothing.
    """
    clean = raw.replace("```json", "").replace("```", "").strip()
    root = json.loads(clean)
    if not isinstance(root, dict):
        raise ValueError("Clinical review response was incomplete")

    explanation = _text(root.get("explanation")).strip()
    general_rule = _text(root.get("general_rule")).strip()
    question = _text(root.get("check_question")).strip()
    answer = _text(root.get("check_answer")).strip()
    if not (explanation and general_rule and question and answer):
        raise ValueError("Clinical review response was incomplete")

    return {
        "explanation": explanation[:2000],
        "patient_specific_reasoning": _string_array(root.get("patient_specific_reasoning"), 5),
        "general_rule": general_rule[:1000],
        "boundaries_and_exceptions": _string_array(root.get("boundaries_and_exceptions"), 4),
        "memory_hook": _text(root.get("memory_hook")).strip()[:500],
        "check_question": question[:1000],
        "check_answer": answer[:1000],
        "uncertainty_note": _text(root.get("uncertainty_note")).strip()[:1000],
    }
