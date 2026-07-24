"""Persistence for measurable listening-drill attempts."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db.database import get_connection


INTERVAL_LADDER = (1, 3, 7, 14, 30)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _next_interval(drill_id: str, accuracy: float | None, first_pass: bool) -> int:
    conn = get_connection()
    row = conn.execute(
        "SELECT interval_days FROM listening_attempts "
        "WHERE drill_id=? AND unaided_accuracy IS NOT NULL "
        "ORDER BY created_at DESC LIMIT 1",
        (drill_id,),
    ).fetchone()
    conn.close()
    previous = int(row["interval_days"] or 1) if row else 1
    # Help may improve the immediate answer, but only an unaided commit can
    # lengthen the review interval.
    if accuracy is None:
        return 1
    if accuracy < 0.75:
        return 1
    if accuracy < 1.0 or not first_pass:
        return min(3, previous)
    for interval in INTERVAL_LADDER:
        if interval > previous:
            return interval
    return INTERVAL_LADDER[-1]


def record_listening_attempt(attempt: dict[str, Any]) -> int:
    drill_id = str(attempt.get("drill_id") or "")
    total = max(0, int(attempt.get("details_total") or 0))
    correct = max(0, min(total, int(attempt.get("details_correct") or 0)))
    accuracy = correct / total if total else 0.0
    if "assistance_before_commit" in attempt:
        assistance = bool(attempt.get("assistance_before_commit"))
    else:
        assistance = any(
            int(attempt.get(key) or 0) > 0
            for key in ("replay_count", "clean_replay_count", "reveal_count", "repair_count")
        )

    if "unaided_accuracy" in attempt or "assisted_accuracy" in attempt:
        unaided_accuracy = attempt.get("unaided_accuracy")
        unaided_correct = attempt.get("unaided_details_correct")
        unaided_total = attempt.get("unaided_details_total")
        assisted_accuracy = attempt.get("assisted_accuracy")
        assisted_correct = attempt.get("assisted_details_correct")
        assisted_total = attempt.get("assisted_details_total")
    elif assistance:
        unaided_accuracy = unaided_correct = unaided_total = None
        assisted_accuracy, assisted_correct, assisted_total = accuracy, correct, total
    else:
        unaided_accuracy, unaided_correct, unaided_total = accuracy, correct, total
        assisted_accuracy = assisted_correct = assisted_total = None

    if unaided_accuracy is not None:
        unaided_accuracy = max(0.0, min(1.0, float(unaided_accuracy)))
        unaided_total = max(0, int(unaided_total if unaided_total is not None else total))
        unaided_correct = max(0, min(unaided_total, int(unaided_correct or 0)))
    if assisted_accuracy is not None:
        assisted_accuracy = max(0.0, min(1.0, float(assisted_accuracy)))
        assisted_total = max(0, int(assisted_total if assisted_total is not None else total))
        assisted_correct = max(0, min(assisted_total, int(assisted_correct or 0)))

    answer_phase = "unaided" if unaided_accuracy is not None else "assisted"
    first_pass = (
        bool(attempt.get("first_pass_correct"))
        and unaided_accuracy == 1.0
        and not assistance
    )
    interval = _next_interval(drill_id, unaided_accuracy, first_pass)
    now = _utc_now()
    next_due = now + timedelta(days=interval)

    conn = get_connection()
    columns = (
        "created_at", "drill_id", "category", "difficulty", "skill_tags",
        "accent", "pace", "noise_profile", "voice_name", "provider", "audio_source",
        "audio_metadata_json", "answer_text", "answer_details_json", "answer_phase",
        "assistance_before_commit", "details_correct", "details_total",
        "detail_results_json", "unaided_details_correct", "unaided_details_total",
        "unaided_accuracy", "assisted_details_correct", "assisted_details_total",
        "assisted_accuracy", "first_pass_correct", "replay_count", "clean_replay_count",
        "reveal_count", "repair_count", "repair_strategies", "response_latency_seconds",
        "interval_days", "next_due_at", "authenticity_rating", "accent_match_rating",
        "naturalness_rating",
    )
    values = (
        now.isoformat(), drill_id, attempt.get("category"),
        int(attempt.get("difficulty") or 1), json.dumps(attempt.get("skill_tags") or []),
        attempt.get("accent"), attempt.get("pace"), attempt.get("noise_profile"),
        attempt.get("voice_name"), attempt.get("provider"), attempt.get("audio_source"),
        json.dumps(attempt.get("audio_metadata") or {}), attempt.get("answer_text"),
        json.dumps(attempt.get("answer_details") or {}), answer_phase,
        1 if assistance else 0, correct, total,
        json.dumps(attempt.get("detail_results") or []), unaided_correct, unaided_total,
        unaided_accuracy, assisted_correct, assisted_total, assisted_accuracy,
        1 if first_pass else 0, int(attempt.get("replay_count") or 0),
        int(attempt.get("clean_replay_count") or 0), int(attempt.get("reveal_count") or 0),
        int(attempt.get("repair_count") or 0),
        json.dumps(attempt.get("repair_strategies") or []),
        attempt.get("response_latency_seconds"), interval, next_due.isoformat(),
        attempt.get("authenticity_rating"), attempt.get("accent_match_rating"),
        attempt.get("naturalness_rating"),
    )
    placeholders = ",".join("?" for _ in columns)
    cur = conn.execute(
        f"INSERT INTO listening_attempts ({','.join(columns)}) VALUES ({placeholders})",
        values,
    )
    conn.commit()
    attempt_id = int(cur.lastrowid)
    conn.close()
    return attempt_id


def update_listening_assistance(
    attempt_id: int,
    *,
    replay_count: int,
    clean_replay_count: int,
    reveal_count: int,
    repair_strategies: list[str],
) -> None:
    """Persist post-commit help events without changing committed evidence."""
    conn = get_connection()
    row = conn.execute(
        "SELECT repair_strategies FROM listening_attempts WHERE id=?",
        (int(attempt_id),),
    ).fetchone()
    try:
        previous_repairs = json.loads(row["repair_strategies"] or "[]") if row else []
    except (TypeError, ValueError):
        previous_repairs = []
    repairs = list(dict.fromkeys(
        str(value) for value in [*previous_repairs, *repair_strategies] if value
    ))
    conn.execute(
        """UPDATE listening_attempts
           SET replay_count=MAX(replay_count, ?),
               clean_replay_count=MAX(clean_replay_count, ?),
               reveal_count=MAX(reveal_count, ?),
               repair_count=MAX(repair_count, ?),
               repair_strategies=?
           WHERE id=?""",
        (
            max(0, int(replay_count)), max(0, int(clean_replay_count)),
            max(0, int(reveal_count)), len(repairs), json.dumps(repairs),
            int(attempt_id),
        ),
    )
    conn.commit()
    conn.close()


def update_listening_ratings(
    attempt_id: int,
    authenticity: int | None,
    accent_match: int | None,
    naturalness: int | None,
) -> None:
    values = [
        min(5, max(1, int(v))) if v is not None else None
        for v in (authenticity, accent_match, naturalness)
    ]
    conn = get_connection()
    conn.execute(
        "UPDATE listening_attempts SET authenticity_rating=?, accent_match_rating=?, "
        "naturalness_rating=? WHERE id=?",
        (*values, attempt_id),
    )
    conn.commit()
    conn.close()


def list_listening_attempts(limit: int = 1000) -> list[dict[str, Any]]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM listening_attempts ORDER BY created_at DESC LIMIT ?",
        (max(1, int(limit)),),
    ).fetchall()
    conn.close()
    results = []
    for row in rows:
        item = dict(row)
        json_defaults = {
            "skill_tags": [],
            "repair_strategies": [],
            "detail_results_json": [],
            "audio_metadata_json": {},
            "answer_details_json": {},
        }
        for key, default in json_defaults.items():
            try:
                item[key] = json.loads(item.get(key) or json.dumps(default))
            except (TypeError, ValueError):
                item[key] = default
        results.append(item)
    return results


def listening_validation_summary() -> dict[str, Any]:
    conn = get_connection()
    row = conn.execute(
        """SELECT COUNT(*) AS rated,
                  AVG(authenticity_rating) AS authenticity,
                  AVG(accent_match_rating) AS accent_match,
                  AVG(naturalness_rating) AS naturalness
           FROM listening_attempts
           WHERE authenticity_rating IS NOT NULL
              OR accent_match_rating IS NOT NULL
              OR naturalness_rating IS NOT NULL"""
    ).fetchone()
    conn.close()
    return dict(row) if row else {"rated": 0}
