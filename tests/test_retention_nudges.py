"""Tests for the pass-2 retention hooks: days-since-last-session, the
due-by-tomorrow SRS count, and the tomorrow-mission preview that powers the
session-end toast."""
import os
import shutil
import sqlite3
import tempfile
import unittest


class TestRetentionQueries(unittest.TestCase):
    """Against a real SQLite temp DB (same pattern as test_database.py)."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        self.backup_dir = os.path.join(self.tmpdir, "backups")
        import config as cfg
        self._orig_db = cfg.DB_PATH
        self._orig_backup = cfg.DB_BACKUP_DIR
        cfg.DB_PATH = self.db_path
        cfg.DB_BACKUP_DIR = self.backup_dir

        from app.db.database import SCHEMA_SQL, _insert_default_settings
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA_SQL)
        conn.commit()
        _insert_default_settings(conn)
        conn.close()

    def tearDown(self):
        import config as cfg
        cfg.DB_PATH = self._orig_db
        cfg.DB_BACKUP_DIR = self._orig_backup
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_analyzed_session(self, days_ago: int = 0) -> int:
        from datetime import datetime, timedelta, timezone
        from app.db.queries import create_session, finalize_session, get_connection
        sid = create_session(
            mode="encounter", case_name="Test", case_id="c1",
            eval_template=None, voice_backend="demo",
            raw_case_json={}, raw_eval_json=None,
        )
        finalize_session(sid, 60, {"summary_feedback": "test"})
        if days_ago:
            when = (
                datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days_ago)
            ).isoformat()
            conn = get_connection()
            conn.execute("UPDATE sessions SET created_at=? WHERE id=?", (when, sid))
            conn.commit()
            conn.close()
        return sid

    # ── get_days_since_last_session ─────────────────────────────────────────

    def test_days_since_none_for_new_user(self):
        from app.db.queries import get_days_since_last_session
        self.assertIsNone(get_days_since_last_session())

    def test_days_since_ignores_unanalyzed_sessions(self):
        from app.db.queries import create_session, get_days_since_last_session
        create_session(
            mode="encounter", case_name="Test", case_id="c1",
            eval_template=None, voice_backend="demo",
            raw_case_json={}, raw_eval_json=None,
        )
        self.assertIsNone(get_days_since_last_session())

    def test_days_since_zero_when_practiced_today(self):
        from app.db.queries import get_days_since_last_session
        self._make_analyzed_session()
        self.assertEqual(get_days_since_last_session(), 0)

    def test_days_since_counts_calendar_days(self):
        from app.db.queries import get_days_since_last_session
        self._make_analyzed_session(days_ago=5)
        self.assertEqual(get_days_since_last_session(), 5)

    def test_days_since_uses_most_recent_session(self):
        from app.db.queries import get_days_since_last_session
        self._make_analyzed_session(days_ago=10)
        self._make_analyzed_session(days_ago=2)
        self.assertEqual(get_days_since_last_session(), 2)

    # ── get_due_count_by ────────────────────────────────────────────────────

    def _insert_error_item(self, key: str, due_at: str, state: str = "learning"):
        from datetime import datetime, timezone
        from app.db.queries import get_connection
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        conn = get_connection()
        conn.execute(
            "INSERT INTO error_items"
            " (key, category, original, corrected, state, due_at, first_seen, last_seen)"
            " VALUES (?, 'grammar', 'o', 'c', ?, ?, ?, ?)",
            (key, state, due_at, now, now),
        )
        conn.commit()
        conn.close()

    def test_due_count_by_includes_tomorrow(self):
        from datetime import datetime, timedelta, timezone
        from app.db.queries import get_due_count, get_due_count_by
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        in_12h = (now + timedelta(hours=12)).isoformat()
        in_5d = (now + timedelta(days=5)).isoformat()
        self._insert_error_item("k1", in_12h)
        self._insert_error_item("k2", in_5d)
        self._insert_error_item("k3", in_12h, state="mastered")
        self.assertEqual(get_due_count(), 0)  # nothing due *now*
        deadline = (now + timedelta(days=2)).isoformat()
        self.assertEqual(get_due_count_by(deadline), 1)  # k1 only

    # ── get_tomorrow_mission_preview ────────────────────────────────────────

    def test_tomorrow_preview_new_user_gets_warmup(self):
        from app.db.queries import get_tomorrow_mission_preview
        preview = get_tomorrow_mission_preview()
        self.assertEqual(preview.get("priority"), "warmup")
        self.assertTrue(preview.get("title"))

    def test_tomorrow_preview_prefers_srs_due_tomorrow(self):
        from datetime import datetime, timedelta, timezone
        from app.db.queries import get_tomorrow_mission_preview
        self._make_analyzed_session()
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        self._insert_error_item("k1", (now + timedelta(hours=20)).isoformat())
        preview = get_tomorrow_mission_preview()
        self.assertEqual(preview.get("priority"), "srs_review")

    def test_tomorrow_preview_always_has_title(self):
        from app.db.queries import get_tomorrow_mission_preview
        self._make_analyzed_session()
        preview = get_tomorrow_mission_preview()
        self.assertTrue(preview.get("title"))


class TestTomorrowToastGating(unittest.TestCase):
    """The toast module's pure gating (no Tk window is created)."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        import config as cfg
        self._orig_db = cfg.DB_PATH
        self._orig_backup = cfg.DB_BACKUP_DIR
        cfg.DB_PATH = os.path.join(self.tmpdir, "test.db")
        cfg.DB_BACKUP_DIR = os.path.join(self.tmpdir, "backups")
        from app.db.database import SCHEMA_SQL, _insert_default_settings
        conn = sqlite3.connect(cfg.DB_PATH)
        conn.executescript(SCHEMA_SQL)
        conn.commit()
        _insert_default_settings(conn)
        conn.close()

    def tearDown(self):
        import config as cfg
        cfg.DB_PATH = self._orig_db
        cfg.DB_BACKUP_DIR = self._orig_backup
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_skipped_when_milestone_shown(self):
        from app.ui import tomorrow_toast
        shown = tomorrow_toast.maybe_show(None, milestone_shown=True)
        self.assertFalse(shown)
        # Not marked as consumed — a later session today can still show it.
        from app.db.queries import get_setting
        self.assertEqual(get_setting("tomorrow_toast_date", ""), "")

    def test_shows_once_per_day(self):
        from datetime import date
        from unittest.mock import patch
        from app.ui import tomorrow_toast
        with patch.object(tomorrow_toast, "_show_toast") as mock_show:
            self.assertTrue(tomorrow_toast.maybe_show(None, dev_mode=True))
            self.assertTrue(mock_show.called)
            mock_show.reset_mock()
            self.assertFalse(tomorrow_toast.maybe_show(None, dev_mode=True))
            self.assertFalse(mock_show.called)
        from app.db.queries import get_setting
        self.assertEqual(get_setting("tomorrow_toast_date"), date.today().isoformat())


if __name__ == "__main__":
    unittest.main()
