"""Deterministic guardrails around AI-generated scores."""
from __future__ import annotations

from typing import Any


def _as_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _user_word_count(transcript: list[dict]) -> int:
    if not transcript:
        return 0
    return sum(
        len(str(t.get("text") or "").split())
        for t in transcript
        if t and isinstance(t, dict) and t.get("role") == "user"
    )


def build_score_reliability(
    analysis: dict,
    transcript: list[dict],
    eval_data: dict | None = None,
    case_data: dict | None = None,
) -> dict:
    """Return a reliability badge for AI-estimated practice scores.

    This does not make the score official. It tells the learner how much
    evidence the app had when producing the estimate.
    """
    analysis = analysis or {}
    transcript = transcript or []
    eval_data = eval_data or {}
    case_data = case_data or {}
    from app.analysis.score_domains import is_everyday_case
    everyday = is_everyday_case(case_data)
    scores = analysis.get("overall_scores") or {}
    numeric_scores = [_as_float(v) for v in scores.values()]
    numeric_scores = [v for v in numeric_scores if v is not None]
    avg_score = round(sum(numeric_scores) / len(numeric_scores), 1) if numeric_scores else None

    checklist = analysis.get("checklist_results") or []
    required = [item for item in checklist if item.get("required")]
    evidence_items = [
        item for item in required
        if item.get("passed") is False or bool(str(item.get("evidence") or "").strip())
    ]
    if required:
        evidence_rate = len(evidence_items) / len(required)
    elif everyday:
        # Everyday rubrics intentionally have no clinical checklist. Transcript
        # length and presence of the requested metric scores are the evidence.
        evidence_rate = 1.0 if numeric_scores else 0.0
    else:
        evidence_rate = 1.0 if checklist else 0.0
    words = _user_word_count(transcript)

    flags: list[str] = []
    if words < 80:
        flags.append("short_transcript")
    if required and evidence_rate < 0.65:
        flags.append("limited_checklist_evidence")
    if not numeric_scores:
        flags.append("missing_scores")
    if case_data.get("exam_mode"):
        flags.append("practice_estimate_not_official")

    if "missing_scores" in flags:
        confidence = "low"
    elif words >= 180 and evidence_rate >= 0.75:
        confidence = "high"
    elif words >= 80 and evidence_rate >= 0.5:
        confidence = "medium"
    else:
        confidence = "low"

    practice_band = None
    percent = None
    if avg_score is not None:
        # Scores are stored 0-100 (LOG-32); ``to_ten`` also accepts legacy 0-10
        # analyses. Multiplying the raw 0-100 average by 10 is what printed a
        # "725.0%" practice estimate on every real session.
        from app.analysis.score_scale import to_ten
        percent = round(to_ten(avg_score) * 10.0, 1)
        if everyday and percent >= 80:
            practice_band = "strong real-life response"
        elif everyday and percent >= 70:
            practice_band = "functional with a clear next step"
        elif everyday and percent >= 60:
            practice_band = "developing"
        elif everyday:
            practice_band = "needs guided retry"
        elif percent >= 80:
            practice_band = "strong"
        elif percent >= 70:
            practice_band = "likely pass range"
        elif percent >= 60:
            practice_band = "borderline"
        else:
            practice_band = "high risk"

    return {
        "confidence": confidence,
        "avg_score": avg_score,
        "practice_percent": percent,
        "practice_band": practice_band,
        "evidence_rate": round(evidence_rate, 2),
        "user_word_count": words,
        "flags": flags,
        "notice": (
            "Scores are AI-estimated everyday speaking feedback, not a proficiency test. "
            "Use the cited turns, unaided listening evidence, and repeated retries to judge progress."
            if everyday else
            "Scores are AI-estimated practice feedback, not an official OET, OSCE, "
            "residency, or institutional result. Use checklist evidence and trend "
            "over repeated attempts to judge readiness."
        ),
    }
