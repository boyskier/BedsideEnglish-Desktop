"""Diagnostic profile helpers."""
from __future__ import annotations

from datetime import datetime
from typing import Any


def _score(row: dict, col: str) -> float | None:
    """Read a stored score onto the 0-10 scale this module reports in.

    Mirrors Kotlin `Diagnostic.kt:12` exactly, including its defensive shape:
    scores are stored 0-100 since LOG-32, but rows written before that migration
    (and any restored from an old backup) are still 0-10, and both have to land
    on the same readout.
    """
    from app.analysis.score_scale import to_ten

    return to_ten(row.get(col))


def build_diagnostic_profile(sessions: list[dict]) -> dict[str, Any]:
    """Build a learner profile from diagnostic or recent scored sessions."""
    from app.analysis.score_domains import clinical_sessions
    sessions = clinical_sessions(sessions)
    scored = [
        row for row in sessions
        if any(_score(row, col) is not None for col in (
            "grammar_score", "medical_accuracy_score", "clinical_reasoning_score",
            "professionalism_score", "fluency_score",
        ))
    ]
    diagnostics = [row for row in scored if row.get("case_id") == "diagnostic_english_baseline"]
    source = diagnostics[:1] or scored[:5]
    if not source:
        return {
            "has_profile": False,
            "level": "Not diagnosed",
            "summary": "Run the 10-minute diagnostic to generate a personal roadmap.",
            "priorities": ["Run diagnostic", "Complete one patient encounter", "Review first corrections"],
        }

    cols = {
        "grammar": "grammar_score",
        "medical vocabulary": "medical_accuracy_score",
        "structure": "clinical_reasoning_score",
        "rapport": "professionalism_score",
        "fluency": "fluency_score",
    }
    averages = {}
    for label, col in cols.items():
        vals = [_score(row, col) for row in source]
        vals = [v for v in vals if v is not None]
        if vals:
            averages[label] = round(sum(vals) / len(vals), 1)

    overall = round(sum(averages.values()) / len(averages), 1) if averages else 0.0
    if overall >= 8.5:
        level = "C1 clinical communicator"
    elif overall >= 7.2:
        level = "B2+ clinical communicator"
    elif overall >= 6.0:
        level = "B1-B2 developing communicator"
    else:
        level = "A2-B1 supported communicator"

    weakest = sorted(averages, key=averages.get)[:3]
    priorities = [f"Raise {name} from {averages[name]:.1f}/10" for name in weakest]
    last = source[0].get("created_at")
    try:
        last_date = datetime.fromisoformat(last).strftime("%Y-%m-%d") if last else ""
    except Exception:
        last_date = str(last or "")[:10]

    return {
        "has_profile": True,
        "level": level,
        "overall": overall,
        "averages": averages,
        "last_diagnostic": last_date,
        "summary": f"Estimated level: {level}. Overall practice score {overall:.1f}/10.",
        "priorities": priorities,
    }
