import sqlite3

import config

from app.db.database import SCHEMA_SQL, init_db
from app.db.listening_queries import (
    list_listening_attempts,
    record_listening_attempt,
    update_listening_assistance,
    update_listening_ratings,
)


def _make_db(path):
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    conn.close()


def _attempt(**overrides):
    value = {
        "drill_id": "airport_gate_time",
        "category": "Travel & Transit",
        "difficulty": 1,
        "skill_tags": ["letters_numbers", "times"],
        "accent": "uk",
        "pace": "fast",
        "noise_profile": "cafe",
        "voice_name": "Kore",
        "provider": "gemini_tts",
        "audio_source": "gemini_tts",
        "audio_metadata": {"duration_seconds": 2.4},
        "answer_text": "gate B twelve, six forty",
        "details_correct": 2,
        "details_total": 2,
        "detail_results": [{"key": "gate", "correct": True}],
        "first_pass_correct": True,
        "replay_count": 0,
        "clean_replay_count": 0,
        "reveal_count": 0,
        "repair_count": 0,
        "repair_strategies": [],
        "response_latency_seconds": 4.2,
    }
    value.update(overrides)
    return value


def test_listening_attempt_round_trip_and_ratings(tmp_path, monkeypatch):
    path = tmp_path / "listening.db"
    monkeypatch.setattr(config, "DB_PATH", str(path))
    _make_db(path)

    attempt_id = record_listening_attempt(_attempt())
    update_listening_ratings(attempt_id, 5, 4, 5)
    rows = list_listening_attempts()
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == attempt_id
    assert row["skill_tags"] == ["letters_numbers", "times"]
    assert row["audio_metadata_json"] == {"duration_seconds": 2.4}
    assert row["answer_phase"] == "unaided"
    assert row["unaided_accuracy"] == 1.0
    assert row["assisted_accuracy"] is None
    assert row["interval_days"] == 3
    assert (row["authenticity_rating"], row["accent_match_rating"], row["naturalness_rating"]) == (5, 4, 5)


def test_failed_recall_resets_interval(tmp_path, monkeypatch):
    path = tmp_path / "listening.db"
    monkeypatch.setattr(config, "DB_PATH", str(path))
    _make_db(path)
    record_listening_attempt(_attempt())
    record_listening_attempt(_attempt(details_correct=0, first_pass_correct=False))
    rows = list_listening_attempts()
    assert rows[0]["interval_days"] == 1


def test_assisted_perfect_answer_is_stored_but_does_not_advance_interval(
    tmp_path, monkeypatch,
):
    path = tmp_path / "listening.db"
    monkeypatch.setattr(config, "DB_PATH", str(path))
    _make_db(path)

    record_listening_attempt(_attempt())
    record_listening_attempt(_attempt(
        replay_count=1,
        first_pass_correct=False,
        assistance_before_commit=True,
        unaided_details_correct=None,
        unaided_details_total=None,
        unaided_accuracy=None,
        assisted_details_correct=2,
        assisted_details_total=2,
        assisted_accuracy=1.0,
    ))
    row = list_listening_attempts()[0]

    assert row["answer_phase"] == "assisted"
    assert row["unaided_accuracy"] is None
    assert row["assisted_accuracy"] == 1.0
    assert row["interval_days"] == 1
    assert row["first_pass_correct"] == 0


def test_post_commit_help_events_are_logged_without_changing_unaided_score(
    tmp_path, monkeypatch,
):
    path = tmp_path / "listening.db"
    monkeypatch.setattr(config, "DB_PATH", str(path))
    _make_db(path)
    attempt_id = record_listening_attempt(_attempt())

    update_listening_assistance(
        attempt_id,
        replay_count=2,
        clean_replay_count=1,
        reveal_count=1,
        repair_strategies=["repeat", "slow"],
    )
    row = list_listening_attempts()[0]

    assert row["unaided_accuracy"] == 1.0
    assert row["assisted_accuracy"] is None
    assert row["reveal_count"] == 1
    assert row["replay_count"] == 2
    assert row["clean_replay_count"] == 1
    assert row["repair_strategies"] == ["repeat", "slow"]


def test_init_db_migrates_legacy_listening_rows_conservatively(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    monkeypatch.setattr(config, "DB_PATH", str(path))
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE listening_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            drill_id TEXT NOT NULL,
            category TEXT,
            difficulty INTEGER NOT NULL,
            skill_tags TEXT NOT NULL,
            accent TEXT,
            pace TEXT,
            noise_profile TEXT,
            voice_name TEXT,
            provider TEXT,
            audio_source TEXT,
            audio_metadata_json TEXT,
            answer_text TEXT,
            details_correct INTEGER NOT NULL,
            details_total INTEGER NOT NULL,
            detail_results_json TEXT NOT NULL,
            first_pass_correct INTEGER NOT NULL DEFAULT 0,
            replay_count INTEGER NOT NULL DEFAULT 0,
            clean_replay_count INTEGER NOT NULL DEFAULT 0,
            reveal_count INTEGER NOT NULL DEFAULT 0,
            repair_count INTEGER NOT NULL DEFAULT 0,
            repair_strategies TEXT NOT NULL,
            response_latency_seconds REAL,
            interval_days INTEGER NOT NULL DEFAULT 1,
            next_due_at TEXT NOT NULL,
            authenticity_rating INTEGER,
            accent_match_rating INTEGER,
            naturalness_rating INTEGER
        );
    """)
    base = (
        "2026-01-01T00:00:00", "legacy", None, 1, "[]", None, None, None,
        None, None, None, "{}", "B12", 2, 2, "[]", 1,
    )
    conn.execute(
        """INSERT INTO listening_attempts (
             created_at, drill_id, category, difficulty, skill_tags, accent,
             pace, noise_profile, voice_name, provider, audio_source,
             audio_metadata_json, answer_text, details_correct, details_total,
             detail_results_json, first_pass_correct, replay_count,
             clean_replay_count, reveal_count, repair_count, repair_strategies,
             interval_days, next_due_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (*base, 0, 0, 0, 0, "[]", 1, "2026-01-02T00:00:00"),
    )
    conn.execute(
        """INSERT INTO listening_attempts (
             created_at, drill_id, category, difficulty, skill_tags, accent,
             pace, noise_profile, voice_name, provider, audio_source,
             audio_metadata_json, answer_text, details_correct, details_total,
             detail_results_json, first_pass_correct, replay_count,
             clean_replay_count, reveal_count, repair_count, repair_strategies,
             interval_days, next_due_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (*base, 1, 0, 0, 1, '["repeat"]', 1, "2026-01-02T00:00:00"),
    )
    conn.commit()
    conn.close()

    init_db()
    rows = list_listening_attempts()
    assisted = next(row for row in rows if row["repair_count"] == 1)
    clean = next(row for row in rows if row["repair_count"] == 0)

    assert assisted["answer_phase"] == "assisted"
    assert assisted["unaided_accuracy"] is None
    assert assisted["assisted_accuracy"] == 1.0
    assert clean["answer_phase"] == "unaided"
    assert clean["unaided_accuracy"] == 1.0
