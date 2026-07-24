"""Tests for get_confidence_trend and related DB helpers (Task B)."""
import json
import os
import sqlite3
import tempfile
from datetime import datetime, timezone, timedelta

import pytest


# ── Fixture: in-memory (temp file) DB with the new fluency columns ────────────

@pytest.fixture()
def tmp_db(monkeypatch, tmp_path):
    """Patch config.DB_PATH to a fresh temp DB with the full schema."""
    db_path = str(tmp_path / "sessions_test.db")
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", db_path)

    from app.db.database import init_db
    init_db()

    yield db_path


def _insert_session(db_path: str, created_at: str, **fm) -> int:
    """Insert a minimal session row with fluency columns."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.execute(
        """INSERT INTO sessions
           (created_at, mode, case_name, raw_transcript, raw_case_json,
            duration_seconds, raw_claude_response, voice_backend,
            user_word_count, words_per_minute, filler_rate,
            talk_time_ratio, avg_response_gap_seconds)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            created_at, "encounter", "test", "[]", "{}", 120, '{"overall_scores":{}}', "mock",
            fm.get("user_word_count"), fm.get("words_per_minute"),
            fm.get("filler_rate"), fm.get("talk_time_ratio"),
            fm.get("avg_response_gap_seconds"),
        ),
    )
    conn.commit()
    sid = cur.lastrowid
    conn.close()
    return sid


# ── Tests ──────────────────────────────────────────────────────────────────────

def test_confidence_trend_empty(tmp_db):
    from app.db.queries import get_confidence_trend
    trend = get_confidence_trend(days=7)
    assert trend["this_week"] == {}
    assert trend["prior_week"] == {}


def test_confidence_trend_this_week(tmp_db):
    from app.db.queries import get_confidence_trend
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    recent = (now - timedelta(days=2)).isoformat()
    _insert_session(tmp_db, recent,
                    user_word_count=100, words_per_minute=90.0,
                    filler_rate=5.0, talk_time_ratio=0.6,
                    avg_response_gap_seconds=2.5)
    _insert_session(tmp_db, recent,
                    user_word_count=120, words_per_minute=110.0,
                    filler_rate=3.0, talk_time_ratio=0.7,
                    avg_response_gap_seconds=1.5)

    trend = get_confidence_trend(days=7)
    tw = trend["this_week"]
    assert tw["session_count"] == 2
    assert abs(tw["avg_wpm"] - 100.0) < 0.1   # (90+110)/2
    assert abs(tw["avg_filler_rate"] - 4.0) < 0.1  # (5+3)/2


def test_confidence_trend_prior_week(tmp_db):
    from app.db.queries import get_confidence_trend
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    old = (now - timedelta(days=10)).isoformat()
    _insert_session(tmp_db, old,
                    user_word_count=80, words_per_minute=70.0,
                    filler_rate=12.0, talk_time_ratio=0.4,
                    avg_response_gap_seconds=4.0)

    trend = get_confidence_trend(days=7)
    pw = trend["prior_week"]
    assert pw["session_count"] == 1
    assert pw["avg_wpm"] == 70.0


def test_save_fluency_metrics_persists(tmp_db):
    from app.db.queries import save_fluency_metrics, get_session
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    sid = _insert_session(tmp_db, now, user_word_count=50)
    fm = {
        "user_word_count": 150,
        "words_per_minute": 95.5,
        "filler_rate": 6.2,
        "talk_time_ratio": 0.65,
        "avg_response_gap_seconds": 2.1,
    }
    save_fluency_metrics(sid, fm)
    row = get_session(sid)
    assert row["user_word_count"] == 150
    assert abs(row["words_per_minute"] - 95.5) < 0.01
    assert abs(row["filler_rate"] - 6.2) < 0.01


def test_get_mastered_this_week_count(tmp_db):
    from app.db.queries import get_mastered_this_week
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    conn = sqlite3.connect(tmp_db)
    conn.execute(
        """INSERT INTO error_items
           (key, category, original, corrected, explanation, state,
            seen_count, correct_streak, interval_days, due_at,
            first_seen, last_seen, absent_streak, lapses)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("k1", "grammar", "was go", "went", "past tense", "mastered",
         3, 3, 30, now.isoformat(), now.isoformat(),
         (now - timedelta(days=2)).isoformat(), 0, 0),
    )
    conn.execute(
        """INSERT INTO error_items
           (key, category, original, corrected, explanation, state,
            seen_count, correct_streak, interval_days, due_at,
            first_seen, last_seen, absent_streak, lapses)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("k2", "grammar", "was go old", "went", "past tense", "mastered",
         3, 3, 30, now.isoformat(), now.isoformat(),
         (now - timedelta(days=10)).isoformat(), 0, 0),
    )
    conn.commit()
    conn.close()

    count = get_mastered_this_week(days=7)
    assert count == 1  # only k1 (last_seen 2 days ago) counts


def test_register_session_presence_updates_last_seen(tmp_db):
    from app.db.queries import register_session_presence, get_all_error_items
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    conn = sqlite3.connect(tmp_db)
    conn.execute(
        """INSERT INTO error_items
           (key, category, original, corrected, explanation, state,
            seen_count, correct_streak, interval_days, due_at,
            first_seen, last_seen, absent_streak, lapses)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("k1", "grammar", "was go", "went", "past tense", "learning",
         1, 1, 1, now.isoformat(), now.isoformat(),
         (now - timedelta(days=10)).isoformat(), 2, 0),  # absent_streak is 2
    )
    conn.commit()
    conn.close()

    # Call register_session_presence with no present keys. k1 is absent, absent_streak becomes 3.
    # It should graduate/promote because 3 >= _ABSENCE_PROMOTE (which is 3).
    register_session_presence([])

    items = get_all_error_items()
    assert len(items) == 1
    assert items[0]["absent_streak"] == 0
    # last_seen should be updated to today, not 10 days ago!
    last_seen_dt = datetime.fromisoformat(items[0]["last_seen"])
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    assert (now_utc - last_seen_dt).total_seconds() < 10

