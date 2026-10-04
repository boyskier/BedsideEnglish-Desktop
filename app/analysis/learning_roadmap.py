"""Learning-roadmap helpers for IMG medical-English practice.

The app deliberately avoids pretending to be a full clinical-case product. This
module keeps the guidance anchored on spoken English subskills that help IMGs
function in US-style clinical learning environments: patient-friendly wording,
clarification, handover structure, teach-back, interview answers, and repair of
recurring language errors.
"""
from __future__ import annotations

import json
from typing import Any

from app.analysis import score_scale


RoadmapCard = dict[str, Any]


_METRIC_LABELS = {
    "grammar": "Grammar",
    "medical_accuracy": "Medical vocabulary",
    "clinical_reasoning": "Structure",
    "professionalism": "Rapport",
    "communication_fluency": "Fluency",
    "fluency": "Fluency",
}


_SKILL_AREAS: list[RoadmapCard] = [
    {
        # LOG-28 audit: this area was missing from the desktop roadmap entirely.
        # The presentation feature exists (presentation_builder chains an
        # encounter transcript into an Attending Case Presentation) but nothing
        # on the dashboard ever routed a learner to it.
        "key": "attending_presentation",
        "title": "Present to a Senior",
        "target": "Turn a completed patient interview into a focused oral case presentation.",
        "cta": "Present Latest Patient",
        "route": {"tab": "encounter", "action": "present_latest"},
        "case_ids": set(),
        "weak_metrics": {"clinical_reasoning", "professionalism", "communication_fluency"},
        "base_priority": 78,
    },
    {
        "key": "foundations",
        "title": "Clinical English Foundations",
        "target": "Warm openings, symptom questions, empathy, and clean sentence frames.",
        "cta": "Start Foundations",
        "route": {"tab": "encounter", "system": "foundations"},
        "case_ids": set(),
        "weak_metrics": {"grammar", "communication_fluency", "fluency"},
        "base_priority": 82,
    },
    {
        "key": "plain_language",
        "title": "Plain-Language Explanations",
        "target": "Explain jargon like hypertension, biopsy, fasting, and side effect in patient English.",
        "cta": "Start Plain-Language Drill",
        "route": {"tab": "encounter", "system": "drills", "case_id": "drill_plain_language"},
        "case_ids": {"drill_plain_language"},
        "weak_metrics": {"medical_accuracy", "professionalism"},
        "base_priority": 76,
    },
    {
        "key": "register_switching",
        "title": "Register Switching",
        "target": "Say the same idea for a patient, a nurse/team member, and an attending.",
        "cta": "Start Register Drill",
        "route": {"tab": "encounter", "system": "drills", "case_id": "drill_register_switching"},
        "case_ids": {"drill_register_switching"},
        "weak_metrics": {"medical_accuracy", "clinical_reasoning", "professionalism"},
        "base_priority": 74,
    },
    {
        "key": "clinical_mediation",
        "title": "Clinical Mediation",
        "target": "Convert patient words to team/chart English, then back to patient language.",
        "cta": "Start Mediation Drill",
        "route": {"tab": "encounter", "system": "drills", "case_id": "drill_mediation_patient_team"},
        "case_ids": {"drill_mediation_patient_team"},
        "weak_metrics": {"medical_accuracy", "clinical_reasoning", "professionalism"},
        "base_priority": 72,
    },
    {
        "key": "clarify_orders",
        "title": "Clinical Survival English",
        "target": "Clarify unclear instructions, read back numbers, and speak up safely.",
        "cta": "Start Clarifying Drill",
        "route": {"tab": "encounter", "system": "drills", "case_id": "drill_clarify_orders"},
        "case_ids": {"drill_clarify_orders"},
        "weak_metrics": {"communication_fluency", "fluency", "professionalism"},
        "base_priority": 71,
    },
    {
        "key": "listening_relay",
        "title": "Listening and Read-Back",
        "target": "Catch doses, timing, abbreviations, and instructions, then repeat them accurately.",
        "cta": "Start Read-Back Drill",
        "route": {"tab": "encounter", "system": "drills", "case_id": "drill_rapid_readback"},
        "case_ids": {"drill_rapid_readback", "drill_listening_instructions", "drill_listening_handover", "drill_listening"},
        "weak_metrics": {"communication_fluency", "fluency"},
        "base_priority": 70,
    },
    {
        "key": "sbar_handover",
        "title": "SBAR and Team Communication",
        "target": "Sound organized when calling a senior, signing out, or asking for help.",
        "cta": "Practice SBAR",
        "route": {"tab": "encounter", "system": "drills", "case_id": "handover_night_shift"},
        "case_ids": {"handover_night_shift"},
        "weak_metrics": {"clinical_reasoning", "professionalism"},
        "base_priority": 64,
    },
    {
        "key": "img_interview",
        "title": "IMG Residency Interview English",
        "target": "Tell specific stories, explain transitions, and answer IMG-specific questions clearly.",
        "cta": "Open IMG Interview",
        "route": {"tab": "interview", "category": "img_specific"},
        "case_ids": set(),
        "weak_metrics": {"professionalism", "grammar"},
        "base_priority": 58,
    },
]


def _coerce_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _avg(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def _case_json(row: dict) -> dict:
    raw = row.get("raw_case_json") or "{}"
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _metric_averages(sessions: list[dict]) -> dict[str, float]:
    buckets: dict[str, list[float]] = {
        "grammar": [],
        "medical_accuracy": [],
        "clinical_reasoning": [],
        "professionalism": [],
        "communication_fluency": [],
    }
    score_cols = {
        "grammar": "grammar_score",
        "medical_accuracy": "medical_accuracy_score",
        "clinical_reasoning": "clinical_reasoning_score",
        "professionalism": "professionalism_score",
        "communication_fluency": "fluency_score",
    }
    for row in sessions:
        for metric, col in score_cols.items():
            val = _coerce_float(row.get(col))
            if val is not None:
                buckets[metric].append(val)
    return {metric: avg for metric, vals in buckets.items() if (avg := _avg(vals)) is not None}


def _practiced_case_ids(sessions: list[dict]) -> set[str]:
    ids: set[str] = set()
    for row in sessions:
        case_id = row.get("case_id")
        if case_id:
            ids.add(str(case_id))
        parsed = _case_json(row)
        if parsed.get("id"):
            ids.add(str(parsed["id"]))
    return ids


def build_us_clinical_english_roadmap(
    sessions: list[dict],
    due_count: int = 0,
    error_stats: dict | None = None,
    max_items: int = 4,
) -> list[RoadmapCard]:
    """Return prioritized dashboard cards for US-facing medical English study."""
    from app.analysis.score_domains import clinical_sessions
    sessions = clinical_sessions(sessions)
    total = len(sessions)
    averages = _metric_averages(sessions)
    practiced = _practiced_case_ids(sessions)
    weakest_metric = min(averages, key=averages.get) if averages else None
    weakest_score = averages.get(weakest_metric) if weakest_metric else None

    cards: list[RoadmapCard] = []
    if due_count >= 3:
        cards.append({
            "key": "my_mistakes",
            "title": "Practice My Mistakes",
            "target": "Turn recurring corrections into automatic spoken phrases.",
            "reason": f"{due_count} correction(s) are due for spaced review.",
            "status": "Due now",
            "cta": f"Review {due_count} error(s)",
            "route": {"tab": "encounter", "action": "review"},
            "priority": 100 + min(due_count, 10),
        })

    from app.analysis.presentation_builder import is_presentable

    has_presentable = any(is_presentable(row) for row in sessions)
    has_presentation = any(
        str(row.get("mode") or "").lower() == "presentation" for row in sessions
    )

    for area in _SKILL_AREAS:
        area_case_ids = area.get("case_ids", set())
        practiced_area = bool(area_case_ids and area_case_ids.intersection(practiced))
        priority = int(area["base_priority"])
        reason = "Build this core skill for US clinical settings."
        status = "Build next"

        if area["key"] == "attending_presentation" and has_presentable and not has_presentation:
            priority += 30
            reason = "Use your latest interview while the patient details are still fresh."
            status = "Ready now"
        elif area["key"] == "attending_presentation" and not has_presentable:
            priority -= 35
            reason = "Complete a patient encounter first; the same patient will carry forward."
            status = "After an encounter"
        elif total == 0 and area["key"] == "foundations":
            priority += 28
            reason = "Start here: it lowers the barrier before harder cases."
            status = "Start here"
        elif weakest_metric in area.get("weak_metrics", set()) and weakest_score is not None:
            priority += 18
            label = _METRIC_LABELS.get(weakest_metric, weakest_metric or "this skill")
            # Unconditional /10, byte-identical to LearningRoadmap.kt:250. This
            # module was excluded from the golden suite solely because the two
            # apps disagreed on the stored scale; matching Kotlin here is what
            # makes it pinnable again (LOG-32).
            reason = (
                f"Your recent {label} average is "
                f"{score_scale.to_ten_strict(weakest_score):.1f}/10."
            )
            status = "Needs attention"
        elif practiced_area:
            priority -= 18
            reason = "You have practiced this recently; keep it in rotation."
            status = "Maintain"
        elif total >= 3 and area["key"] in {"sbar_handover", "img_interview"}:
            priority += 8
            reason = "You have enough practice history to add higher-stakes English."

        card = dict(area)
        card.pop("case_ids", None)
        card.pop("weak_metrics", None)
        card.pop("base_priority", None)
        card.update({
            "reason": reason,
            "status": status,
            "priority": priority,
            "avg_scores": averages,
            "total_sessions": total,
        })
        cards.append(card)

    cards.sort(key=lambda c: c.get("priority", 0), reverse=True)
    return cards[:max_items]


def build_post_session_practice_plan(analysis: dict, session: dict | None = None) -> list[RoadmapCard]:
    """Create deterministic next-step advice for the feedback window."""
    session = session or {}
    scores = analysis.get("overall_scores") or {}
    corrections = analysis.get("corrections") or []
    fluency = analysis.get("fluency_metrics") or {}
    from app.analysis.score_domains import is_everyday_session, normalize_survival_scores
    everyday = is_everyday_session(session)
    everyday_scores = normalize_survival_scores(scores) if everyday else {}

    plan: list[RoadmapCard] = []
    if corrections:
        plan.append({
            "title": "Repair today's exact mistakes",
            "target": "Read each corrected sentence aloud three times, then run Practice My Mistakes.",
            "reason": f"{len(corrections)} correction(s) were saved for SRS review.",
            "cta": "Practice corrections",
        })

    # The model reports 0-100 (LOG-32) while every threshold below is on the
    # 0-10 readout; ``to_ten`` also tolerates legacy 0-10 analyses.
    fluency_score = score_scale.to_ten(scores.get("communication_fluency", scores.get("fluency")))
    wpm = _coerce_float(fluency.get("wpm"))
    filler_density = _coerce_float(fluency.get("filler_density"))
    if (fluency_score is not None and fluency_score < 7.0) or (wpm is not None and wpm < 90):
        plan.append({
            "title": "Shadow one better version",
            "target": "Use the Shadowing tab: listen, pause, imitate, then say it once without looking.",
            "reason": "This converts edited English into mouth memory.",
            "cta": "Use Shadowing",
        })
    if filler_density is not None and filler_density > 8:
        plan.append({
            "title": "Replace fillers with calm pauses" if everyday else "Replace fillers with clinical pauses",
            "target": "Practice a two-second silent pause before answering difficult questions.",
            "reason": f"Filler density was {filler_density:.1f}%.",
            "cta": "Repeat with pauses",
        })

    med_vocab = None if everyday else score_scale.to_ten(scores.get("medical_accuracy"))
    structure = None if everyday else score_scale.to_ten(scores.get("clinical_reasoning"))
    professionalism = None if everyday else score_scale.to_ten(scores.get("professionalism"))
    if everyday:
        naturalness = score_scale.to_ten(everyday_scores.get("naturalness"))
        interaction = score_scale.to_ten(everyday_scores.get("interaction"))
        repair = score_scale.to_ten(everyday_scores.get("comprehension_repair"))
        if naturalness is not None and naturalness < 7.0:
            plan.append({
                "title": "Make one response sound more natural",
                "target": "Say the corrected everyday response three times, then use it in a new situation.",
                "reason": "Natural everyday wording is the clearest next step from this session.",
                "cta": "Practice natural phrasing",
            })
        if interaction is not None and interaction < 7.0:
            plan.append({
                "title": "Complete the conversational job",
                "target": "Practice one fitting response: answer, ask back, choose, decline, or end politely.",
                "reason": "Real-life success depends on a response that fits the moment, not on speaking longer.",
                "cta": "Retry the situation",
            })
        if repair is not None and repair < 7.0:
            plan.append({
                "title": "Use a repair phrase out loud",
                "target": "Practice: 'Sorry, was that B12?' and 'Could you say the last part again?'.",
                "reason": "Clarification and read-back are successful real-life communication.",
                "cta": "Practice clarification",
            })
    if med_vocab is not None and med_vocab < 7.0:
        plan.append({
            "title": "Plain-language drill",
            "target": "Explain five medical words without using another medical word.",
            "reason": "US patient communication rewards clear, everyday wording.",
            "cta": "Plain-language drill",
        })
    if structure is not None and structure < 7.0:
        plan.append({
            "title": "Register switching drill",
            "target": "Say one idea three ways: patient-friendly, team update, attending one-liner.",
            "reason": "US clinical English depends on changing register for the listener.",
            "cta": "Register switching",
        })
    if professionalism is not None and professionalism < 7.0:
        plan.append({
            "title": "Empathy and repair phrases",
            "target": "Practice: acknowledge emotion, ask permission, summarize, check understanding.",
            "reason": "Rapport language is often the fastest score gain for IMGs.",
            "cta": "Empathy drill",
        })

    if len(plan) < 3:
        case_name = session.get("case_name") or "the same scenario"
        plan.append({
            "title": "Repeat once with one constraint",
            "target": "Run a short second attempt and focus on only one target phrase family.",
            "reason": f"Repeating {case_name} immediately makes feedback stick.",
            "cta": "Repeat session",
        })

    return plan[:4]
