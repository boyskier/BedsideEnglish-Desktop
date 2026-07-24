"""Tests for the SRS error-tracker loop (queries + srs_engine bridge)."""
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import config
from app.db import database, queries
from app.analysis import srs_engine


def _fresh_db():
    tmpdir = tempfile.mkdtemp()
    config.DB_PATH = os.path.join(tmpdir, "test.db")
    conn = sqlite3.connect(config.DB_PATH)
    conn.executescript(database.SCHEMA_SQL)
    conn.commit()
    conn.close()
    return tmpdir


class TestFuzzyReoccurrence(unittest.TestCase):
    def setUp(self):
        self._tmp = _fresh_db()

    def test_rephrased_correction_collapses_to_one_item(self):
        srs_engine.ingest_corrections(
            [{"corrected": "Could you describe the pain for me?", "category": "grammar",
              "original": "tell me about pain"}], session_id=1)
        # Same correction re-tagged with trivial differences (punctuation, an
        # article) — exactly the noise the AI introduces every session.
        srs_engine.ingest_corrections(
            [{"corrected": "Could you describe the pain for me", "category": "grammar",
              "original": "tell me about the pain"}], session_id=2)
        stats = queries.get_error_item_stats()
        self.assertEqual(stats["total"], 1, "trivial rephrasing should not create a 2nd row")
        items = queries.get_all_error_items()
        self.assertEqual(items[0]["seen_count"], 2)

    def test_reoccurrence_makes_item_due_and_resets_streak(self):
        keys = srs_engine.ingest_corrections(
            [{"corrected": "How long have you had it?", "category": "grammar"}], 1)
        (key,) = tuple(keys)
        queries.update_error_item_review(key, True)  # streak 1
        # Re-occurrence: same mistake again → due now, streak reset.
        srs_engine.ingest_corrections(
            [{"corrected": "How long have you had it?", "category": "grammar"}], 2)
        due = queries.get_due_error_items()
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["correct_streak"], 0)


class TestUpdateAfterReview(unittest.TestCase):
    def setUp(self):
        self._tmp = _fresh_db()
        self._keys = srs_engine.ingest_corrections(
            [{"corrected": "Could you describe the pain?", "category": "grammar"}], 1)
        self._key = next(iter(self._keys))

    def _targets(self):
        return [{"key": self._key, "corrected": "Could you describe the pain?"}]

    def test_absent_verdict_does_not_penalise(self):
        # A second target with a prior streak, but the review returns a verdict
        # only for the first target. The original bug coerced the missing verdict
        # to False and reset the streak; it must now be a no-op.
        keys2 = srs_engine.ingest_corrections(
            [{"corrected": "Do you have any allergies?", "category": "history"}], 2)
        k1 = next(iter(keys2))
        queries.update_error_item_review(k1, True)  # streak 1 on the 2nd item
        targets = [
            {"key": self._key, "corrected": "Could you describe the pain?"},
            {"key": k1, "corrected": "Do you have any allergies?"},
        ]
        srs_engine.update_after_review(
            [{"item": 'used the improved form: "Could you describe the pain?"', "met": True}],
            targets,
        )
        item1 = [i for i in queries.get_all_error_items() if i["key"] == k1][0]
        self.assertEqual(item1["correct_streak"], 1, "absent verdict must be a no-op")

    def test_index_fallback_matches_when_text_differs(self):
        srs_engine.update_after_review(
            [{"item": "paraphrased item without quotes", "met": True}],
            self._targets(),
        )
        item = queries.get_all_error_items()[0]
        self.assertEqual(item["correct_streak"], 1)

    def test_quoted_match_records_correct(self):
        srs_engine.update_after_review(
            [{"item": 'used the improved form: "Could you describe the pain?"', "met": True}],
            self._targets(),
        )
        item = queries.get_all_error_items()[0]
        self.assertEqual(item["correct_streak"], 1)

    def test_failure_increments_lapses(self):
        srs_engine.update_after_review(
            [{"item": 'used the improved form: "Could you describe the pain?"', "met": False}],
            self._targets(),
        )
        item = queries.get_all_error_items()[0]
        self.assertEqual(item["lapses"], 1)
        self.assertEqual(item["correct_streak"], 0)


class TestAbsencePromotion(unittest.TestCase):
    def setUp(self):
        self._tmp = _fresh_db()
        self._keys = srs_engine.ingest_corrections(
            [{"corrected": "Have you had any allergies?", "category": "grammar"}], 1)

    def test_absence_eventually_promotes(self):
        # The error never recurs across several clean sessions.
        for _ in range(config.SRS_ABSENCE_PROMOTE_SESSIONS):
            srs_engine.register_absence(set(), session_id=99)
        item = queries.get_all_error_items()[0]
        self.assertEqual(item["correct_streak"], 1, "absence should grant one credit")
        self.assertEqual(item["absent_streak"], 0)

    def test_presence_resets_absence(self):
        srs_engine.register_absence(set(), 2)  # absent_streak -> 1
        # It recurs → present, absence cleared.
        srs_engine.ingest_corrections(
            [{"corrected": "Have you had any allergies?", "category": "grammar"}], 3)
        item = queries.get_all_error_items()[0]
        self.assertEqual(item["absent_streak"], 0)


class TestLeech(unittest.TestCase):
    def setUp(self):
        self._tmp = _fresh_db()

    def test_repeated_failures_flag_leech(self):
        keys = srs_engine.ingest_corrections(
            [{"corrected": "stubborn phrase here", "category": "grammar"}], 1)
        key = next(iter(keys))
        for _ in range(config.SRS_LEECH_LAPSES):
            queries.update_error_item_review(key, False)
        stats = queries.get_error_item_stats()
        self.assertGreaterEqual(stats["leech"], 1)
        self.assertTrue(queries.is_leech(queries.get_all_error_items()[0]))


class TestErrorDomainIsolation(unittest.TestCase):
    def setUp(self):
        self._tmp = _fresh_db()
        now = __import__("datetime").datetime.now().isoformat()
        conn = sqlite3.connect(config.DB_PATH)
        conn.execute(
            """INSERT INTO error_items
               (key, category, corrected, state, seen_count, correct_streak,
                interval_days, due_at, first_seen, last_seen, absent_streak,
                lapses, domain)
               VALUES ('everyday-only', 'naturalness', 'Sounds good', 'learning',
                       1, 0, 1, ?, ?, ?, 0, 0, 'everyday')""",
            (now, now, now),
        )
        conn.commit()
        conn.close()

    def test_everyday_rows_are_invisible_to_clinical_srs(self):
        self.assertEqual(queries.get_due_error_items(), [])
        self.assertEqual(queries.get_all_active_error_items(), [])
        self.assertEqual(queries.get_all_error_items(), [])
        self.assertEqual(queries.get_due_count(), 0)
        self.assertEqual(queries.get_error_item_stats()["total"], 0)

    def test_everyday_rows_cannot_be_reviewed_or_absence_promoted(self):
        queries.update_error_item_review("everyday-only", True)
        queries.register_session_presence(set())
        conn = sqlite3.connect(config.DB_PATH)
        row = conn.execute(
            "SELECT correct_streak, absent_streak FROM error_items WHERE key='everyday-only'"
        ).fetchone()
        conn.close()
        self.assertEqual(row, (0, 0))


class TestSRSEngineDbErrors(unittest.TestCase):
    def setUp(self):
        self._tmp = _fresh_db()

    @patch("app.db.queries.upsert_error_item", side_effect=sqlite3.Error("DB error"))
    def test_ingest_corrections_swallows_db_exception(self, mock_upsert):
        keys = srs_engine.ingest_corrections(
            [{"corrected": "test", "category": "grammar"}], 1
        )
        self.assertEqual(keys, set())

    @patch("app.db.queries.register_session_presence", side_effect=sqlite3.Error("DB error"))
    def test_register_absence_swallows_db_exception(self, mock_reg):
        # Should not raise any exception
        srs_engine.register_absence({1}, 1)

    @patch("app.db.queries.update_error_item_review", side_effect=sqlite3.Error("DB error"))
    def test_update_after_review_swallows_db_exception(self, mock_update):
        # Should not raise any exception
        srs_engine.update_after_review(
            [{"item": 'used the improved form: "Could you describe the pain?"', "met": True}],
            [{"key": "k1", "corrected": "Could you describe the pain?"}]
        )

    def test_ingest_corrections_database_error_on_one_item_does_not_abort_others(self):
        from unittest.mock import MagicMock
        
        # We want upsert_error_item to raise an error on first call, but succeed on second.
        orig_upsert = queries.upsert_error_item
        calls = []
        
        def fake_upsert(*args, **kwargs):
            calls.append(kwargs.get("corrected"))
            if kwargs.get("corrected") == "first":
                raise sqlite3.Error("DB error on first")
            return orig_upsert(*args, **kwargs)
            
        with patch("app.db.queries.upsert_error_item", side_effect=fake_upsert):
            keys = srs_engine.ingest_corrections(
                [
                    {"corrected": "first", "category": "grammar"},
                    {"corrected": "second", "category": "grammar"}
                ], 1
            )
            
        # We expect "second" to be successfully ingested and its normalized key returned
        self.assertEqual(len(calls), 2, "Should try to ingest both corrections")
        self.assertIn("second", keys)


class TestUpdateAfterReviewEdgeCases(unittest.TestCase):
    def setUp(self):
        self._tmp = _fresh_db()

    def test_update_after_review_empty_targets(self):
        # Should return immediately and do nothing
        srs_engine.update_after_review([{"item": "test", "met": True}], [])

    def test_update_after_review_checklist_items_no_quotes(self):
        keys = srs_engine.ingest_corrections(
            [{"corrected": "Could you describe the pain?", "category": "grammar"}], 1)
        key = next(iter(keys))
        
        # Item has no quotes, index fallback should apply
        srs_engine.update_after_review(
            [{"item": "used the improved form without quotes", "met": True}],
            [{"key": key, "corrected": "Could you describe the pain?"}]
        )
        item = queries.get_all_error_items()[0]
        self.assertEqual(item["correct_streak"], 1)

    def test_update_after_review_checklist_items_single_quote(self):
        keys = srs_engine.ingest_corrections(
            [{"corrected": "Could you describe the pain?", "category": "grammar"}], 1)
        key = next(iter(keys))
        
        # Item has only one quote (e.g. used the improved form: "Could you describe)
        # Should fallback to index since index 1 exists in split
        srs_engine.update_after_review(
            [{"item": 'used the improved form: "Could you describe', "met": True}],
            [{"key": key, "corrected": "Could you describe the pain?"}]
        )
        item = queries.get_all_error_items()[0]
        self.assertEqual(item["correct_streak"], 1)

    def test_update_after_review_targets_contains_none_or_non_dict(self):
        keys = srs_engine.ingest_corrections(
            [{"corrected": "Could you describe the pain?", "category": "grammar"}], 1)
        key = next(iter(keys))
        
        # Targets has a None value inside, should swallow exception and return
        srs_engine.update_after_review(
            [{"item": 'used the improved form: "Could you describe the pain?"', "met": True}],
            [None, {"key": key, "corrected": "Could you describe the pain?"}]  # type: ignore[list-item]
        )
        # Verify that because of the exception on targets[0] (None), the loop was aborted
        # so the second target (key) is NOT updated and stays at streak 0.
        item = queries.get_all_error_items()[0]
        self.assertEqual(item["correct_streak"], 0)

    def test_update_after_review_targets_contains_none_does_not_abort_loop(self):
        keys = srs_engine.ingest_corrections(
            [{"corrected": "Could you describe the pain?", "category": "grammar"}], 1)
        key = next(iter(keys))
        
        # Targets has a None value inside, but we assert it does NOT abort the loop,
        # so the second target (key) should be processed and successfully updated to streak 1.
        srs_engine.update_after_review(
            [None, {"item": 'used the improved form: "Could you describe the pain?"', "met": True}],  # type: ignore[list-item]
            [None, {"key": key, "corrected": "Could you describe the pain?"}]  # type: ignore[list-item]
        )
        item = queries.get_all_error_items()[0]
        self.assertEqual(item["correct_streak"], 1, "The loop should not abort on None and should process the next valid item")


if __name__ == "__main__":
    unittest.main()
