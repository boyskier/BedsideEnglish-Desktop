"""Tests for L1-interference correction category aggregation."""
import json
import unittest

from app.analysis.l1_stats import aggregate_categories, CATEGORY_LABELS


def _session(corrections):
    return {"corrections": json.dumps(corrections)}


class TestAggregateCategories(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(aggregate_categories([]), {})

    def test_counts_and_orders_by_frequency(self):
        sessions = [
            _session([{"category": "articles"}, {"category": "articles"},
                      {"category": "konglish"}]),
            _session([{"category": "articles"}]),
        ]
        result = aggregate_categories(sessions)
        self.assertEqual(list(result.items()), [("articles", 3), ("konglish", 1)])

    def test_untagged_corrections_skipped(self):
        sessions = [_session([{"original": "x", "corrected": "y"}, {"category": ""}])]
        self.assertEqual(aggregate_categories(sessions), {})

    def test_unknown_category_maps_to_other(self):
        sessions = [_session([{"category": "weird-new-tag"}])]
        self.assertEqual(aggregate_categories(sessions), {"other": 1})

    def test_normalizes_case_and_spaces(self):
        sessions = [_session([{"category": " Verb Tense "}])]
        self.assertEqual(aggregate_categories(sessions), {"verb_tense": 1})

    def test_handles_bad_rows(self):
        sessions = [
            {"corrections": None},
            {"corrections": "not json"},
            {"corrections": json.dumps("a string")},
            _session(["not a dict", {"category": "plurals"}]),
            {},
        ]
        self.assertEqual(aggregate_categories(sessions), {"plurals": 1})

    def test_all_prompt_categories_have_labels(self):
        for key in ("articles", "plurals", "verb_tense", "prepositions", "word_order",
                    "word_choice", "konglish", "register", "pronunciation", "other"):
            self.assertIn(key, CATEGORY_LABELS)


if __name__ == "__main__":
    unittest.main()
