"""Progress report helpers focused on evidence of improvement."""
from __future__ import annotations

import json
from typing import Any


_SCORE_COLS = [
    "grammar_score",
    "medical_accuracy_score",
    "clinical_reasoning_score",
    "professionalism_score",
    "fluency_score",
]


def _avg(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


def _score_avg(session: dict) -> float | None:
    """Average the session's scores on the 0-10 scale this report renders in.

    **Knowing divergence from Kotlin (LOG-32).** `ProgressReport.kt:153` prints
    "${recentAvg}/10" without converting, so on real 0-100 rows Android renders
    "70.0/10" - a defect in Android, which this project may not edit. Converting
    here keeps the desktop honest without touching it.

    The golden vectors still pass: their recorded arguments are 0-10 sample
    values authored in `GoldenExportTest.kt`, so `to_ten`'s defensive branch
    never fires during comparison. The equivalence that the vectors prove - the
    averaging, trend and bullet logic - is untouched.
    """
    from app.analysis.score_scale import to_ten

    vals = [v for v in (to_ten(session.get(col)) for col in _SCORE_COLS) if v is not None]
    return _avg(vals)


def _analysis(session: dict) -> dict:
    raw = session.get("raw_claude_response")
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}


def _metric_from_analysis(session: dict, section: str, key: str) -> float | None:
    try:
        value = (_analysis(session).get(section) or {}).get(key)
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _window_delta(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    split = max(1, min(5, len(values) // 3 or 1))
    early = _avg(values[:split])
    recent = _avg(values[-split:])
    if early is None or recent is None:
        return None
    return round(recent - early, 1)


def build_progress_report(
    sessions: list[dict],
    error_stats: dict | None = None,
) -> dict[str, Any]:
    from app.analysis.score_domains import clinical_sessions
    sessions = sorted(
        [s for s in clinical_sessions(sessions) if s.get("raw_claude_response")],
        key=lambda s: s.get("created_at") or "",
    )
    error_stats = error_stats or {}
    if not sessions:
        return {
            "has_data": False,
            "headline": "No progress report yet",
            "summary": "Complete at least two analyzed sessions to see improvement evidence.",
            "bullets": [],
        }

    score_values = [v for s in sessions if (v := _score_avg(s)) is not None]
    filler_values = [
        v for s in sessions
        if (v := _metric_from_analysis(s, "fluency_metrics", "filler_density")) is not None
    ]
    wpm_values = [
        v for s in sessions
        if (v := _metric_from_analysis(s, "fluency_metrics", "wpm")) is not None
    ]
    intelligibility_values = [
        v for s in sessions
        if (v := _metric_from_analysis(s, "intelligibility", "score")) is not None
    ]

    score_delta = _window_delta(score_values)
    filler_delta = _window_delta(filler_values)
    wpm_delta = _window_delta(wpm_values)
    intel_delta = _window_delta(intelligibility_values)

    bullets = []
    if score_delta is not None:
        direction = "up" if score_delta >= 0 else "down"
        bullets.append(f"Average practice score is {direction} {abs(score_delta):.1f} points from your early sessions.")
    if filler_delta is not None:
        direction = "down" if filler_delta <= 0 else "up"
        bullets.append(f"Filler-word density is {direction} {abs(filler_delta):.1f} percentage points.")
    if wpm_delta is not None:
        direction = "up" if wpm_delta >= 0 else "down"
        bullets.append(f"Speaking pace is {direction} {abs(wpm_delta):.1f} WPM.")
    if intel_delta is not None:
        direction = "up" if intel_delta >= 0 else "down"
        bullets.append(f"Intelligibility coaching score is {direction} {abs(intel_delta):.1f} points.")
    mastered = int(error_stats.get("mastered") or 0)
    active = int(error_stats.get("active") or 0)
    if mastered or active:
        bullets.append(f"Error tracker: {mastered} mastered, {active} still active.")
    if not bullets:
        bullets.append("Keep practicing: trend metrics need more sessions before they become meaningful.")

    recent_avg = _avg(score_values[-5:]) if score_values else None
    headline = "Your clinical English is building evidence"
    if score_delta is not None and score_delta > 0:
        headline = "Your clinical English is improving"
    elif score_delta is not None and score_delta < -0.5:
        headline = "Recent sessions show a dip to review"

    return {
        "has_data": True,
        "headline": headline,
        "session_count": len(sessions),
        "recent_average_score": recent_avg,
        "score_delta": score_delta,
        "filler_delta": filler_delta,
        "wpm_delta": wpm_delta,
        "intelligibility_delta": intel_delta,
        "active_errors": active,
        "mastered_errors": mastered,
        "summary": f"{len(sessions)} analyzed session(s). Recent average: {recent_avg if recent_avg is not None else 'N/A'}/10.",
        "bullets": bullets,
    }


def format_progress_report(report: dict[str, Any]) -> str:
    lines = [
        "MedVoiceTrainer Progress Report",
        report.get("headline", "Progress Report"),
        report.get("summary", ""),
    ]
    for bullet in report.get("bullets") or []:
        lines.append(f"- {bullet}")
    lines.append("Scores are practice estimates; trends across repeated sessions are more meaningful than one score.")
    return "\n".join(line for line in lines if line)
