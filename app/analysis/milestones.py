"""Practice milestones — recognition moments that turn users into fans.

Retention research (and Duolingo/Anki folklore) agrees on one cheap, honest
lever: *notice* the user's effort at meaningful thresholds and hand them an
artifact worth showing someone. This module is the noticing half: a fixed
ladder of lifetime thresholds (sessions, spoken minutes, streak days, mistakes
mastered), checked after each analyzed session. The celebration dialog +
shareable PNG card are the showing half (``app/ui/milestone_dialog.py``,
``share_card_image.render_milestone_card``).

Design constraints
------------------
* **Deterministic and replayable** — pure function over lifetime stats + the
  persisted already-celebrated set; no clocks, no randomness.
* **Never spammy** — everything crossed is *marked* at once, but only the top
  few are *celebrated* (an existing power user upgrading mustn't get eight
  stacked dialogs).
* **Local-first** — the celebrated set lives in the settings table; telemetry
  (if enabled) only ever sees the fixed milestone id.
"""
from __future__ import annotations

import json
from typing import Callable, Optional

# The ladder. (id, metric, threshold, English label). Labels are looked up via
# i18n at display time using key ``milestone.<id>`` with this text as default.
MILESTONES: list[tuple[str, str, int, str]] = [
    ("sessions_1",   "sessions", 1,   "First session complete — the hardest step is behind you"),
    ("sessions_10",  "sessions", 10,  "10 practice sessions"),
    ("sessions_25",  "sessions", 25,  "25 practice sessions"),
    ("sessions_50",  "sessions", 50,  "50 practice sessions"),
    ("sessions_100", "sessions", 100, "100 practice sessions"),
    ("sessions_250", "sessions", 250, "250 practice sessions"),
    ("minutes_60",   "minutes",  60,  "1 hour of English spoken out loud"),
    ("minutes_300",  "minutes",  300, "5 hours of English spoken out loud"),
    ("minutes_1000", "minutes",  1000, "1,000 minutes of English spoken out loud"),
    ("streak_3",     "streak",   3,   "3-day practice streak"),
    ("streak_7",     "streak",   7,   "7-day practice streak"),
    ("streak_14",    "streak",   14,  "14-day practice streak"),
    ("streak_30",    "streak",   30,  "30-day practice streak"),
    ("mastered_1",   "mastered", 1,   "First mistake mastered — it won't fool you again"),
    ("mastered_10",  "mastered", 10,  "10 mistakes mastered"),
    ("mastered_25",  "mastered", 25,  "25 mistakes mastered"),
    ("mastered_50",  "mastered", 50,  "50 mistakes mastered"),
]

_SETTING_KEY = "milestones_celebrated"
# Celebrate at most this many at once; the rest are marked silently.
MAX_CELEBRATED_AT_ONCE = 3


def crossed(stats: dict) -> list[dict]:
    """Every milestone whose threshold ``stats`` meets, in ladder order."""
    out = []
    for mid, metric, threshold, label in MILESTONES:
        try:
            value = int(stats.get(metric) or 0)
        except (TypeError, ValueError):
            value = 0
        if value >= threshold:
            out.append({"id": mid, "metric": metric, "threshold": threshold,
                        "label": label})
    return out


def check_and_mark_new(
    stats: Optional[dict] = None,
    get_setting: Optional[Callable[..., str]] = None,
    set_setting: Optional[Callable[[str, str], None]] = None,
) -> list[dict]:
    """Return the milestones to celebrate right now, marking ALL crossed ones.

    Celebrated = newly crossed since the last check, capped to the
    ``MAX_CELEBRATED_AT_ONCE`` highest-threshold ones per metric-diverse order
    (so a returning user with a big backlog gets one tasteful dialog, not a
    pile). Everything crossed is persisted regardless, so skipped ones are
    never celebrated late and stale.
    """
    if get_setting is None or set_setting is None:
        from app.db.queries import get_setting as _g, set_setting as _s
        get_setting = get_setting or _g
        set_setting = set_setting or _s
    if stats is None:
        from app.db.queries import get_lifetime_stats
        stats = get_lifetime_stats()

    try:
        already = set(json.loads(get_setting(_SETTING_KEY, "[]") or "[]"))
    except (TypeError, ValueError):
        already = set()

    all_crossed = crossed(stats)
    new = [m for m in all_crossed if m["id"] not in already]
    if not new:
        return []

    # Persist every crossed id (not just the celebrated subset).
    try:
        set_setting(_SETTING_KEY, json.dumps(sorted({m["id"] for m in all_crossed} | already)))
    except Exception:
        pass

    # Highest thresholds are the most meaningful — celebrate those.
    new.sort(key=lambda m: m["threshold"], reverse=True)
    celebrate = new[:MAX_CELEBRATED_AT_ONCE]

    # Anonymous count of the fixed id only (no free text; contract in telemetry.py).
    try:
        from app import telemetry
        for m in celebrate:
            telemetry.track("milestone", milestone_id=m["id"])
    except Exception:
        pass
    return celebrate


def celebrated_count(get_setting: Optional[Callable[..., str]] = None) -> int:
    """How many milestones this install has unlocked (dashboard flair)."""
    if get_setting is None:
        from app.db.queries import get_setting as _g
        get_setting = _g
    try:
        return len(json.loads(get_setting(_SETTING_KEY, "[]") or "[]"))
    except (TypeError, ValueError):
        return 0
