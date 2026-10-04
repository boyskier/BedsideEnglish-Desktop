"""Generate de-identified share cards for user-facing progress."""
from __future__ import annotations

import json
from datetime import datetime, date

from app.analysis import score_scale


def _analysis(session: dict) -> dict:
    raw = session.get("raw_claude_response")
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}


def _avg_score(scores: dict) -> float | None:
    vals = []
    for value in scores.values():
        try:
            vals.append(float(value))
        except (TypeError, ValueError):
            pass
    return round(sum(vals) / len(vals), 1) if vals else None


def build_share_card(session: dict) -> str:
    """Return a PHI-safe text card for clipboard or social sharing."""
    from app.analysis.score_domains import is_everyday_session

    everyday = is_everyday_session(session)
    analysis = _analysis(session)
    scores = analysis.get("overall_scores") or {}
    avg = _avg_score(scores)
    fluency = analysis.get("fluency_metrics") or {}
    intel = analysis.get("intelligibility") or {}
    reliability = analysis.get("score_reliability") or {}
    corrections = analysis.get("corrections") or []

    try:
        created = datetime.fromisoformat(session.get("created_at", "")).strftime("%Y-%m-%d")
    except Exception:
        created = str(session.get("created_at") or "")[:10]

    lines = [
        "MedVoiceTrainer Practice Card",
        f"Date: {created or 'N/A'}",
        f"Mode: {str(session.get('mode') or 'session').title()}",
    ]
    if avg is not None:
        lines.append(f"Average practice score: {score_scale.to_ten(avg):.1f}/10")
    if reliability.get("confidence"):
        lines.append(f"Score confidence: {reliability['confidence']} (AI-estimated practice feedback)")
    if fluency.get("wpm"):
        lines.append(f"Fluency: {fluency.get('wpm')} WPM, fillers {fluency.get('filler_density', 0)}%")
    if intel.get("grade"):
        lines.append(f"Intelligibility: {intel['grade']} ({intel.get('score', 'N/A')}/10)")
    lines.append(f"Corrections saved: {len(corrections)}")
    if analysis.get("summary_feedback"):
        summary = " ".join(str(analysis["summary_feedback"]).split())
        lines.append(f"Focus: {summary[:220]}{'...' if len(summary) > 220 else ''}")
    if everyday:
        lines.append("No personal conversation details or transcript included.")
    else:
        lines.append("No patient-identifying details or transcript included.")
    return "\n".join(lines)


def build_weekly_confidence_card(
    trend_this_week: dict,
    error_stats: dict,
    streak: int,
) -> str:
    """Return a de-identified weekly confidence card for sharing.
    No names, no transcript, no patient details.
    Carries a subtle app reference so shares are discoverable.
    """
    today = date.today().isoformat()
    minutes = trend_this_week.get("total_speaking_minutes", 0)
    sessions = trend_this_week.get("session_count", 0)
    wpm = trend_this_week.get("avg_wpm")
    filler = trend_this_week.get("avg_filler_rate")
    mastered = error_stats.get("mastered", 0)
    active = error_stats.get("active", 0)

    lines = [
        "MedVoiceTrainer — Weekly Confidence Card",
        f"Week ending: {today}",
        "─" * 36,
    ]
    if sessions:
        lines.append(f"Sessions this week:     {sessions}")
    if minutes:
        lines.append(f"Speaking time:          {round(minutes)} min")
    if wpm:
        lines.append(f"Avg words/min:          {int(wpm)}")
    if filler is not None:
        lines.append(f"Filler rate:            {filler:.1f}%")
    if mastered:
        lines.append(f"Errors graduated:       {mastered}")
    if active:
        lines.append(f"Errors still training:  {active}")
    if streak > 0:
        lines.append(f"Streak:                 {streak} day(s)")
    lines.append("─" * 36)
    lines.append("No transcript or identifying details included.")
    lines.append("MedVoiceTrainer — free, private, BYO-key.")
    return "\n".join(lines)
