"""Daily 5-minute mission selection."""
from __future__ import annotations

from datetime import date
from typing import Any


def _avg(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _metric_averages(sessions: list[dict]) -> dict[str, float]:
    cols = {
        "grammar": "grammar_score",
        "medical_accuracy": "medical_accuracy_score",
        "clinical_reasoning": "clinical_reasoning_score",
        "professionalism": "professionalism_score",
        "fluency": "fluency_score",
    }
    buckets: dict[str, list[float]] = {k: [] for k in cols}
    for row in sessions:
        for key, col in cols.items():
            try:
                value = row.get(col)
                if value is not None:
                    buckets[key].append(float(value))
            except (TypeError, ValueError):
                pass
    return {k: avg for k, vals in buckets.items() if (avg := _avg(vals)) is not None}


_MISSION_BY_WEAK_METRIC = {
    "grammar": {
        "title": "Clean clinical sentence frames",
        "reason": "Your recent grammar score is the lowest signal.",
        "cta": "Start Foundations",
        "route": {"tab": "encounter", "system": "foundations"},
    },
    "medical_accuracy": {
        "title": "Explain jargon in patient English",
        "reason": "Your medical vocabulary/accuracy score needs attention.",
        "cta": "Plain-language drill",
        "route": {"tab": "encounter", "system": "drills", "case_id": "drill_plain_language"},
    },
    "clinical_reasoning": {
        "title": "Organize one idea three ways",
        "reason": "Your structure score is the current bottleneck.",
        "cta": "Register drill",
        "route": {"tab": "encounter", "system": "drills", "case_id": "drill_register_switching"},
    },
    "professionalism": {
        "title": "Empathy and repair phrases",
        "reason": "Your rapport/professionalism score has room to grow.",
        "cta": "Empathy drill",
        "route": {"tab": "encounter", "system": "drills", "case_id": "drill_empathy"},
    },
    "fluency": {
        "title": "Listen, read back, then clarify",
        "reason": "Your fluency score is the lowest recent signal.",
        "cta": "Read-back drill",
        "route": {"tab": "encounter", "system": "drills", "case_id": "drill_rapid_readback"},
    },
}


def build_daily_mission(
    sessions: list[dict],
    due_count: int = 0,
    today: date | None = None,
    open_commitments: list[dict] | None = None,
) -> dict[str, Any]:
    """Pick one high-leverage 5-minute task for today."""
    # A negative due count is a caller bug, not a state to render. Without this
    # the `due_count > 0` branch simply falls through and the learner is shown a
    # weak-metric mission while their actual review queue goes unmentioned.
    # Matches the Android port's contract (ledger LOG-28).
    if due_count < 0:
        raise ValueError(f"due_count cannot be negative: {due_count}")
    from app.analysis.score_domains import clinical_sessions
    sessions = clinical_sessions(sessions)
    today = today or date.today()

    if due_count > 0:
        return {
            "priority": "srs_review",
            "title": "Rescue yesterday's mistakes",
            "reason": f"{due_count} saved correction(s) are due today.",
            "cta": f"Review {due_count} correction(s)",
            "duration_minutes": 5,
            "route": {"tab": "encounter", "action": "review"},
        }

    # A promise made to the AI tutor in a debrief outranks generic practice:
    # it is self-authored, so following through converts reflection into habit.
    # The next encounter's analysis grades it kept/missed automatically.
    if sessions and open_commitments:
        commitment = next(
            (c for c in open_commitments if (c.get("text") or "").strip()), None
        )
        if commitment:
            return {
                "priority": "debrief_commitment",
                "title": "Keep your debrief promise",
                "reason": (
                    "You told your tutor: "
                    f"“{commitment['text'].strip()}” — "
                    "run one encounter and make it happen."
                ),
                "cta": "Practice your promise",
                "duration_minutes": 5,
                "commitment_id": commitment.get("id"),
                "commitment_text": commitment["text"].strip(),
                "route": {"tab": "encounter"},
            }

    if not sessions:
        # A brand-new user's very first action is a short, friendly warm-up
        # conversation — no scores, no level label, no pressure.  We quietly
        # derive a confidence baseline from it for future routing.
        return {
            "priority": "warmup",
            "title": "2-minute warm-up chat",
            "reason": "You already know English — let's just get it out of your mouth. No scores, no pressure.",
            "cta": "Start your warm-up",
            "duration_minutes": 2,
            "route": {"tab": "encounter", "system": "foundations", "case_id": "warmup_chat"},
        }

    averages = _metric_averages(sessions[:20])
    if averages:
        weakest = min(averages, key=averages.get)
        if averages[weakest] < 7.5:
            mission = dict(_MISSION_BY_WEAK_METRIC[weakest])
            mission.update({
                "priority": "weak_metric",
                "weakest_metric": weakest,
                "weakest_score": round(averages[weakest], 1),
                "duration_minutes": 5,
            })
            return mission

    rotation = [
        {
            "title": "Clinical mediation mini drill",
            "reason": "Practice converting patient words into team language and back.",
            "cta": "Mediation drill",
            "route": {"tab": "encounter", "system": "drills", "case_id": "drill_mediation_patient_team"},
        },
        {
            "title": "Clarify one unsafe instruction",
            "reason": "Safe English means repeating, clarifying, and reading back.",
            "cta": "Clarifying drill",
            "route": {"tab": "encounter", "system": "drills", "case_id": "drill_clarify_orders"},
        },
        {
            "title": "SBAR in five minutes",
            "reason": "Keep team communication in rotation.",
            "cta": "Practice SBAR",
            "route": {"tab": "encounter", "system": "drills", "case_id": "handover_night_shift"},
        },
        {
            "title": "Plain-language mini drill",
            "reason": "Patient-friendly explanations are a high-yield habit.",
            "cta": "Plain-language drill",
            "route": {"tab": "encounter", "system": "drills", "case_id": "drill_plain_language"},
        },
        {
            "title": "Residency answer warm-up",
            "reason": "Specific stories make interview English stronger.",
            "cta": "Open IMG interview",
            "route": {"tab": "interview", "category": "img_specific"},
        },
    ]
    mission = dict(rotation[today.toordinal() % len(rotation)])
    mission.update({"priority": "rotation", "duration_minutes": 5})
    return mission
