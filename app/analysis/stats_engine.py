"""LOG-23 — practice statistics, extracted from the SQL that used to compute them.

Ports of Android `analysis/ConfidenceTrendEngine.kt`, `analysis/LifetimeStats.kt`
and `analysis/ErrorTrackerStats.kt` — which are themselves extractions of this
app's own `app/db/queries.py`. The round trip is the point: while the numbers lived
inside SQL they could not be called from a test, so the two apps drifted without
anything noticing. These take already-loaded rows, so `queries.py` keeps the
querying and this keeps the arithmetic.

Two real divergences surfaced while extracting them, both fixed here and described
in PARITY_LEDGER LOG-23:

* the streak counted **deleted** sessions, so trashing a session left its day in
  the streak;
* the error-item rollup was `domain='clinical'` only, so everyday corrections and
  pronunciation findings were invisible in the History tab's counts.
"""
from __future__ import annotations

import datetime
from typing import Any

try:  # pragma: no cover - config import mirrors queries.py
    from app import config as _config

    MASTERY_STREAK = int(getattr(_config, "SRS_MASTERY_STREAK", 3))
    LEECH_LAPSES = int(getattr(_config, "SRS_LEECH_LAPSES", 4))
except Exception:  # pragma: no cover
    MASTERY_STREAK = 3
    LEECH_LAPSES = 4

# Set by the pronunciation ladder for a finding that has been *observed* but not
# yet confirmed by enough evidence to drill. Those rows must never reach the SRS
# counters. The producing feature is LOG-04/LOG-30; until it lands no row carries
# this state, so the guard is inert rather than speculative — but leaving it out
# would mean re-auditing every counter the day pronunciation arrives.
OBSERVED_STATE = "observed"

TRACKED_DOMAINS = {"clinical", "everyday"}


def round_half_up(value: float, digits: int = 0) -> float:
    """Java's `Math.round` — `floor(x + 0.5)`, applied at `digits` precision.

    Python's built-in `round()` is half-to-*even*, so the two disagree on exact
    ties (`round(2.5)` is 2 here, 3 there). These statistics were originally
    written with Python's rounding and re-implemented on Android with
    `Math.round`; Kotlin is the spec now, so the ties follow Kotlin. See
    PARITY_LEDGER LOG-23.
    """
    import math

    factor = 10 ** digits
    return math.floor(value * factor + 0.5) / factor

STATE_ICON = {"new": "🆕", "learning": "📈", "mastered": "✅"}
STATE_ORDER = {"learning": 0, "new": 1, "mastered": 2}


# --- Error tracker (ErrorTrackerStats.kt) ---


def _is_pronunciation(item: dict[str, Any]) -> bool:
    return str(item.get("category") or "").lower().startswith("pronunciation")


def is_tracked(item: dict[str, Any]) -> bool:
    """Rows the History/SRS counters are allowed to see."""
    if item.get("state") == OBSERVED_STATE:
        return False
    return item.get("domain") in TRACKED_DOMAINS or _is_pronunciation(item)


def is_leech(item: dict[str, Any]) -> bool:
    """A still-active item the learner keeps failing."""
    return (
        item.get("state") != "mastered"
        and item.get("state") != OBSERVED_STATE
        and int(item.get("lapses") or 0) >= LEECH_LAPSES
    )


def error_item_stats(items: list[dict[str, Any]]) -> dict[str, int]:
    """Counts by state plus active/total/leech rollups."""
    tracked = [item for item in items if is_tracked(item)]
    new_count = sum(1 for item in tracked if item.get("state") == "new")
    learning = sum(1 for item in tracked if item.get("state") == "learning")
    mastered = sum(1 for item in tracked if item.get("state") == "mastered")
    active = new_count + learning
    return {
        "new": new_count,
        "learning": learning,
        "mastered": mastered,
        "active": active,
        "total": active + mastered,
        "leech": sum(1 for item in tracked if is_leech(item)),
    }


def sorted_for_display(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Learning first, then new, then mastered; most-seen first inside each."""
    return sorted(
        items,
        key=lambda item: (
            STATE_ORDER.get(item.get("state"), 9),
            -int(item.get("seen_count") or 0),
        ),
    )


def progress_dots(item: dict[str, Any]) -> str:
    """Filled dots for correct-streak progress toward mastery."""
    target = max(1, MASTERY_STREAK)
    if item.get("state") == "mastered":
        return "●" * target
    streak = min(max(int(item.get("correct_streak") or 0), 0), target)
    return "●" * streak + "○" * (target - streak)


def due_str(item: dict[str, Any], now: datetime.datetime | None = None) -> str:
    """"—" once mastered, "due now" for today-or-past, "tomorrow", else "in {n}d"."""
    if item.get("state") == "mastered":
        return "—"
    raw = str(item.get("due_at") or "")
    now = now or datetime.datetime.now().astimezone()
    try:
        parsed = datetime.datetime.fromisoformat(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.timezone.utc)
        local_date = parsed.astimezone(now.tzinfo).date()
        days = (local_date - now.date()).days
    except (ValueError, TypeError):
        return raw[:10]
    if days <= 0:
        return "due now"
    if days == 1:
        return "tomorrow"
    return f"in {days}d"


def mistake_line(item: dict[str, Any]) -> str:
    was = str(item.get("original") or "").strip()
    aim = str(item.get("corrected") or "").strip()
    return f"{was}  →  {aim}" if was else aim


def state_icon(item: dict[str, Any]) -> str:
    icon = STATE_ICON.get(str(item.get("state") or ""), "")
    return f"⚠ {icon}" if is_leech(item) else icon


# --- Lifetime totals (LifetimeStats.kt) ---


def _analyzed_non_deleted(sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        s for s in sessions
        if str(s.get("raw_claude_response") or "") and s.get("deleted_at") is None
    ]


def _local_date(created_at: Any) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(str(created_at)[:10])
    except (ValueError, TypeError):
        return None


def compute_streak(sessions: list[dict[str, Any]], today: datetime.date | None = None) -> int:
    """Consecutive calendar days with at least one analyzed, non-deleted session."""
    today = today or datetime.date.today()
    dates = {d for d in (_local_date(s.get("created_at")) for s in _analyzed_non_deleted(sessions)) if d}
    if not dates:
        return 0
    check = today if today in dates else today - datetime.timedelta(days=1)
    streak = 0
    while check in dates:
        streak += 1
        check -= datetime.timedelta(days=1)
    return streak


def has_session_today(sessions: list[dict[str, Any]], today: datetime.date | None = None) -> bool:
    today = today or datetime.date.today()
    return any(_local_date(s.get("created_at")) == today for s in _analyzed_non_deleted(sessions))


def total_sessions_analyzed(sessions: list[dict[str, Any]]) -> int:
    """Analyzed sessions including trashed ones — the home screen's raw total."""
    return sum(1 for s in sessions if str(s.get("raw_claude_response") or ""))


def compute_lifetime_stats(
    sessions: list[dict[str, Any]],
    mastered_count: int,
    today: datetime.date | None = None,
) -> dict[str, int]:
    analyzed = _analyzed_non_deleted(sessions)
    total_seconds = sum(int(s.get("duration_seconds") or 0) for s in analyzed)
    return {
        "sessions": len(analyzed),
        "minutes": int(round_half_up(total_seconds / 60.0)),
        "streak": compute_streak(sessions, today),
        "mastered": mastered_count,
    }


# --- Confidence trend (ConfidenceTrendEngine.kt) ---

_TREND_METRICS = (
    ("avg_word_count", "user_word_count"),
    ("avg_wpm", "words_per_minute"),
    ("avg_filler_rate", "filler_rate"),
    ("avg_talk_time_ratio", "talk_time_ratio"),
    ("avg_response_gap", "avg_response_gap_seconds"),
)


def _avg(values: list[float]) -> float | None:
    return round_half_up(sum(values) / len(values), 2) if values else None


def window_stats(
    sessions: list[dict[str, Any]], from_iso: str, to_iso: str
) -> dict[str, Any]:
    """Fluency averages for one window. Empty dict when nothing measurable landed.

    A session with zero learner words is excluded, not averaged in as a zero: it
    carries no fluency signal, and including it drags every average toward nothing.
    """
    rows = [
        s for s in sessions
        if s.get("deleted_at") is None
        and int(s.get("user_word_count") or 0) > 0
        and from_iso <= str(s.get("created_at") or "") < to_iso
    ]
    if not rows:
        return {}
    stats: dict[str, Any] = {
        "session_count": len(rows),
        "total_speaking_minutes": round_half_up(
            sum(int(r.get("duration_seconds") or 0) / 60.0 for r in rows), 1
        ),
    }
    for out_key, column in _TREND_METRICS:
        stats[out_key] = _avg(
            [float(r[column]) for r in rows if r.get(column) is not None]
        )
    return stats


def compute_trend(
    sessions: list[dict[str, Any]], now_iso: str, week_ago_iso: str, prior_ago_iso: str
) -> dict[str, Any]:
    return {
        "this_week": window_stats(sessions, week_ago_iso, now_iso),
        "prior_week": window_stats(sessions, prior_ago_iso, week_ago_iso),
    }


def pct_delta(v_now: float | None, v_prev: float | None, lower_is_better: bool = False) -> int | None:
    """Percent change, flipped so a positive result always reads as "better"."""
    if v_now is None or v_prev is None or v_prev == 0:
        return None
    pct = int(round_half_up((v_now - v_prev) / v_prev * 100, 0))
    return -pct if lower_is_better else pct
