"""INF-01 — the desktop schema must be a superset-free mirror of Android's Room entities.

Two paths matter and they fail differently:

  * a fresh install runs SCHEMA_SQL, so a column forgotten there is missing forever;
  * an existing learner database runs the ALTER path, so a column forgotten *there*
    is missing only for people who already used the app — the worst kind of bug to
    ship, because every developer machine looks fine.

Both are exercised here.
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

from tools import parity_check_schema  # noqa: E402


# A sessions table as it stood before INF-01: no end_reason, no voice token
# breakdown, no cost_estimated. Only the columns the migration reads or writes
# are reproduced; ALTER does not care about the rest.
_PRE_INF01_SCHEMA = """
CREATE TABLE sessions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at          TEXT NOT NULL,
    mode                TEXT NOT NULL,
    case_name           TEXT NOT NULL,
    voice_backend       TEXT NOT NULL,
    raw_transcript      TEXT NOT NULL,
    raw_case_json       TEXT NOT NULL,
    summary_feedback    TEXT
);
CREATE TABLE error_items (
    key            TEXT PRIMARY KEY,
    category       TEXT,
    original       TEXT,
    corrected      TEXT NOT NULL,
    explanation    TEXT,
    state          TEXT NOT NULL DEFAULT 'new',
    seen_count     INTEGER NOT NULL DEFAULT 0,
    correct_streak INTEGER NOT NULL DEFAULT 0,
    interval_days  INTEGER NOT NULL DEFAULT 1,
    due_at         TEXT NOT NULL,
    first_seen     TEXT NOT NULL,
    last_seen      TEXT NOT NULL,
    last_session_id INTEGER
);
"""


@unittest.skipUnless(
    os.path.isfile(parity_check_schema.ANDROID_ENTITIES),
    "Android checkout not present beside this repo",
)
class TestSchemaMatchesAndroid(unittest.TestCase):
    """Machine comparison against Android's Entities.kt — the ledger's INF-01 gate."""

    def test_no_missing_tables_or_columns(self):
        result = parity_check_schema.compare()
        self.assertEqual(result["missing_tables"], [], "tables missing on desktop")
        self.assertEqual(
            result["missing_columns"], [],
            "columns present in Android Entities.kt but not created by init_db()",
        )

    def test_no_unexplained_desktop_only_columns(self):
        """Desktop-only columns are allowed, but only with a stated reason.

        Silent divergence in this direction is how INF-04 (cross-app backup)
        would later discover it cannot round-trip a session.
        """
        result = parity_check_schema.compare()
        self.assertEqual(result["extra_columns"], [])


class TestMigrationFromPreInf01(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "db", "sessions.db")
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.executescript(_PRE_INF01_SCHEMA)
        conn.executemany(
            "INSERT INTO sessions (created_at, mode, case_name, voice_backend, "
            "raw_transcript, raw_case_json, summary_feedback) VALUES (?,?,?,?,?,?,?)",
            [
                ("2026-01-01T10:00:00", "encounter", "Analyzed case",
                 "gemini", "[]", "{}", "Good history taking."),
                ("2026-01-02T10:00:00", "encounter", "Interrupted case",
                 "gemini", "[]", "{}", None),
                ("2026-01-03T10:00:00", "encounter", "Blank feedback case",
                 "gemini", "[]", "{}", "   "),
            ],
        )
        conn.execute(
            "INSERT INTO error_items (key, category, original, corrected, "
            "explanation, due_at, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?)",
            ("i have pain", "grammar", "I have pain", "I'm in pain", "",
             "2026-01-05T00:00:00", "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _migrate(self):
        import config as cfg
        with patch.object(cfg, "DB_PATH", self.db_path), \
             patch.object(cfg, "DB_BACKUP_DIR", os.path.join(self.tmpdir, "backups")):
            from app.db.database import init_db
            init_db()

    def _columns(self, table):
        conn = sqlite3.connect(self.db_path)
        cols = {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})")}
        conn.close()
        return cols

    def test_adds_voice_token_columns(self):
        self._migrate()
        cols = self._columns("sessions")
        for col in (
            "voice_input_text_tokens", "voice_input_audio_tokens",
            "voice_output_text_tokens", "voice_output_audio_tokens",
            "voice_cached_input_text_tokens", "voice_cached_input_audio_tokens",
            "voice_thinking_tokens", "voice_usage_exact", "cost_estimated",
        ):
            self.assertIn(col, cols)

    def test_adds_pattern_id_to_error_items(self):
        self._migrate()
        self.assertIn("pattern_id", self._columns("error_items"))
        conn = sqlite3.connect(self.db_path)
        value = conn.execute(
            "SELECT pattern_id FROM error_items WHERE key='i have pain'"
        ).fetchone()[0]
        conn.close()
        # Legacy rows carry no rule id and must fall back to surface matching
        # rather than acquiring a fabricated one.
        self.assertEqual(value, "")

    def test_creates_api_usage_events(self):
        self._migrate()
        conn = sqlite3.connect(self.db_path)
        found = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='api_usage_events'"
        ).fetchone()
        conn.close()
        self.assertIsNotNone(found)

    def test_end_reason_backfill_marks_only_sessions_with_feedback(self):
        self._migrate()
        conn = sqlite3.connect(self.db_path)
        rows = dict(conn.execute("SELECT case_name, end_reason FROM sessions"))
        conn.close()
        self.assertEqual(rows["Analyzed case"], "completed")
        # No feedback means the reason is genuinely unknown; guessing "discarded"
        # here would silently suppress a real crash-recovery offer.
        self.assertEqual(rows["Interrupted case"], "in_progress")
        # Whitespace-only feedback is not feedback.
        self.assertEqual(rows["Blank feedback case"], "in_progress")

    def test_migration_is_idempotent(self):
        self._migrate()
        self._migrate()
        conn = sqlite3.connect(self.db_path)
        count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        conn.close()
        self.assertEqual(count, 3)

    def test_existing_rows_survive(self):
        self._migrate()
        conn = sqlite3.connect(self.db_path)
        names = {r[0] for r in conn.execute("SELECT case_name FROM sessions")}
        conn.close()
        self.assertEqual(
            names, {"Analyzed case", "Interrupted case", "Blank feedback case"}
        )


class TestScoreScaleMigration(unittest.TestCase):
    """LOG-32 - the x10 rescale is irreversible, so "exactly once" is the test.

    A second run turns a 70 into a 700 and there is no way to tell afterwards
    which rows were doubled, so the guard matters more than the arithmetic.
    """

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "db", "sessions.db")
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._init()
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO sessions (created_at, mode, case_name, voice_backend, "
            "raw_transcript, raw_case_json, grammar_score, fluency_score, "
            "self_grammar, self_scores_json) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("2026-01-01T10:00:00", "encounter", "Case", "gemini", "[]", "{}",
             7.0, 6.5, 5.0, '{"grammar": 5.0, "fluency": 8.0}'),
        )
        # A row that somehow already holds a 0-100 value: the clamp must stop it
        # becoming 950 rather than trusting that every old row is 0-10.
        conn.execute(
            "INSERT INTO sessions (created_at, mode, case_name, voice_backend, "
            "raw_transcript, raw_case_json, grammar_score) VALUES (?,?,?,?,?,?,?)",
            ("2026-01-02T10:00:00", "encounter", "Already scaled", "gemini",
             "[]", "{}", 95.0),
        )
        conn.commit()
        conn.close()
        # The insert happened after init_db already flagged the migration done,
        # so clear the flag to simulate rows that predate it.
        self._clear_flag()

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _init(self):
        import config as cfg
        with patch.object(cfg, "DB_PATH", self.db_path), \
             patch.object(cfg, "DB_BACKUP_DIR", os.path.join(self.tmpdir, "backups")):
            from app.db.database import init_db
            init_db()

    def _clear_flag(self):
        from app.analysis.score_scale import SCALE_MIGRATION_KEY
        conn = sqlite3.connect(self.db_path)
        conn.execute("DELETE FROM settings WHERE key=?", (SCALE_MIGRATION_KEY,))
        conn.commit()
        conn.close()

    def _scores(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        rows = {
            r["case_name"]: dict(r)
            for r in conn.execute(
                "SELECT case_name, grammar_score, fluency_score, self_grammar, "
                "self_scores_json FROM sessions"
            )
        }
        conn.close()
        return rows

    def test_scales_ai_and_self_columns(self):
        self._init()
        row = self._scores()["Case"]
        self.assertAlmostEqual(row["grammar_score"], 70.0)
        self.assertAlmostEqual(row["fluency_score"], 65.0)
        self.assertAlmostEqual(row["self_grammar"], 50.0)

    def test_scales_self_scores_json(self):
        self._init()
        payload = json.loads(self._scores()["Case"]["self_scores_json"])
        self.assertAlmostEqual(payload["grammar"], 50.0)
        self.assertAlmostEqual(payload["fluency"], 80.0)

    def test_clamps_values_already_on_the_new_scale(self):
        self._init()
        self.assertAlmostEqual(self._scores()["Already scaled"]["grammar_score"], 100.0)

    def test_runs_exactly_once(self):
        self._init()
        first = self._scores()["Case"]["grammar_score"]
        self._init()
        self._init()
        self.assertAlmostEqual(self._scores()["Case"]["grammar_score"], first)

    def test_records_the_guard_flag(self):
        from app.analysis.score_scale import SCALE_MIGRATION_KEY
        self._init()
        conn = sqlite3.connect(self.db_path)
        value = conn.execute(
            "SELECT value FROM settings WHERE key=?", (SCALE_MIGRATION_KEY,)
        ).fetchone()
        conn.close()
        self.assertEqual(value[0], "done")


if __name__ == "__main__":
    unittest.main()
