"""Tests for the milestone engine (app/analysis/milestones)."""
import unittest

from app.analysis import milestones


def _store(initial=None):
    data = dict(initial or {})
    return data, (lambda k, d="": data.get(k, d)), (lambda k, v: data.__setitem__(k, v))


class TestCrossed(unittest.TestCase):
    def test_zero_stats_cross_nothing(self):
        self.assertEqual(milestones.crossed({"sessions": 0, "minutes": 0,
                                             "streak": 0, "mastered": 0}), [])

    def test_thresholds_are_inclusive(self):
        ids = {m["id"] for m in milestones.crossed(
            {"sessions": 10, "minutes": 60, "streak": 3, "mastered": 1})}
        self.assertEqual(
            ids, {"sessions_1", "sessions_10", "minutes_60", "streak_3", "mastered_1"})

    def test_garbage_stats_are_safe(self):
        self.assertEqual(milestones.crossed({"sessions": "abc", "minutes": None}), [])


class TestCheckAndMarkNew(unittest.TestCase):
    def test_first_session_celebrates_once(self):
        data, get, set_ = _store()
        stats = {"sessions": 1, "minutes": 8, "streak": 1, "mastered": 0}
        new = milestones.check_and_mark_new(stats, get, set_)
        self.assertEqual([m["id"] for m in new], ["sessions_1"])
        # Same stats again → already celebrated, nothing new.
        self.assertEqual(milestones.check_and_mark_new(stats, get, set_), [])

    def test_backlog_is_capped_but_all_marked(self):
        """A returning power user must get ONE tasteful dialog, not a pile —
        and the skipped ones must never resurface later."""
        data, get, set_ = _store()
        stats = {"sessions": 60, "minutes": 400, "streak": 8, "mastered": 12}
        new = milestones.check_and_mark_new(stats, get, set_)
        self.assertEqual(len(new), milestones.MAX_CELEBRATED_AT_ONCE)
        # Highest thresholds win.
        self.assertEqual(new[0]["threshold"], 300)
        # Everything crossed was persisted, so nothing re-fires.
        self.assertEqual(milestones.check_and_mark_new(stats, get, set_), [])
        # But the NEXT genuinely new milestone still fires.
        stats2 = dict(stats, sessions=100)
        ids = [m["id"] for m in milestones.check_and_mark_new(stats2, get, set_)]
        self.assertEqual(ids, ["sessions_100"])

    def test_corrupt_setting_is_recovered(self):
        data, get, set_ = _store({"milestones_celebrated": "{{{not json"})
        stats = {"sessions": 1, "minutes": 0, "streak": 0, "mastered": 0}
        new = milestones.check_and_mark_new(stats, get, set_)
        self.assertEqual([m["id"] for m in new], ["sessions_1"])

    def test_celebrated_count(self):
        data, get, set_ = _store()
        self.assertEqual(milestones.celebrated_count(get), 0)
        milestones.check_and_mark_new(
            {"sessions": 10, "minutes": 0, "streak": 0, "mastered": 0}, get, set_)
        self.assertEqual(milestones.celebrated_count(get), 2)  # sessions_1 + sessions_10

    def test_ladder_ids_are_unique(self):
        ids = [m[0] for m in milestones.MILESTONES]
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main()
