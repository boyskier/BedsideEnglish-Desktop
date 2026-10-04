"""Tests for fuzzy error identity (SRS de-duplication across phrasings)."""
import unittest

from app.analysis import error_identity as ei


class TestNormalize(unittest.TestCase):
    def test_strips_punct_and_case(self):
        self.assertEqual(ei.normalize("How LONG, have you?  "), "how long have you")

    def test_empty(self):
        self.assertEqual(ei.normalize(None), "")
        self.assertEqual(ei.normalize(""), "")

    def test_normalize_handles_non_string_types(self):
        # Passing non-string types should be handled gracefully by normalize()
        self.assertEqual(ei.normalize([]), "")  # type: ignore[arg-type]
        self.assertEqual(ei.normalize(123), "123")  # type: ignore[arg-type]


class TestNormalizeAndroidParity(unittest.TestCase):
    """Regression cover for ledger LOG-02 발견 23.

    `normalize` used to turn an apostrophe into a space and to read `\\w`/`\\s`
    with Python's Unicode semantics, while `db/ErrorIdentity.kt` deletes
    apostrophes and matches ASCII only. The same sentence therefore got two
    different identities on the two apps — which is the one thing this function
    exists to prevent. The golden vectors that caught it are
    `my_phrasebook/category_two` and `add_duplicate_normalized_match`.
    """

    def test_apostrophe_is_deleted_not_split(self):
        self.assertEqual(ei.normalize("I'm not sure I follow."), "im not sure i follow")

    def test_curly_apostrophe_too(self):
        self.assertEqual(ei.normalize("I don’t know"), ei.normalize("I don't know"))

    def test_zero_width_characters_do_not_split_a_word(self):
        self.assertEqual(ei.normalize("a﻿b"), "ab")
        self.assertEqual(ei.normalize("a​b"), "ab")

    def test_word_class_is_ascii_only(self):
        # Kotlin's `[^\w\s]` is ASCII, so an accented letter is punctuation to it.
        self.assertEqual(ei.normalize("café visit"), "caf visit")

    def test_contraction_pair_matches_above_threshold(self):
        # The real consequence: two phrasings of one correction have to collapse.
        self.assertGreaterEqual(
            ei.similarity("I'm not sure I follow", "im not sure i follow"), 1.0
        )


class TestSimilarity(unittest.TestCase):
    def test_identical_is_one(self):
        self.assertEqual(ei.similarity("an analgesic", "an analgesic!"), 1.0)

    def test_reordering_caught_by_jaccard(self):
        s = ei.similarity("an analgesic for the pain", "for the pain, an analgesic")
        self.assertGreaterEqual(s, 0.82)

    def test_unrelated_is_low(self):
        self.assertLess(ei.similarity("how long have you had it",
                                       "do you have any allergies"), 0.5)

    def test_blank_is_zero(self):
        self.assertEqual(ei.similarity("", "anything"), 0.0)
        self.assertEqual(ei.similarity(None, "anything"), 0.0)  # type: ignore[arg-type]
        self.assertEqual(ei.similarity("anything", None), 0.0)  # type: ignore[arg-type]
        self.assertEqual(ei.similarity(None, None), 0.0)  # type: ignore[arg-type]


class TestBestMatch(unittest.TestCase):
    def setUp(self):
        self.cands = [
            {"key": "k1", "corrected": "I'll prescribe an analgesic",
             "original": "I give pain killer", "category": "vocab"},
            {"key": "k2", "corrected": "How long have you had the fever?",
             "original": "since when fever", "category": "grammar"},
        ]

    def test_matches_via_corrected_rephrasing(self):
        # Near-identical improved form, trivial edits → collapse onto k2.
        m = ei.best_match("How long have you had the fever?",
                          "since when the fever", "grammar", self.cands)
        self.assertEqual(m, "k2")

    def test_matches_via_original_fingerprint(self):
        # The AI re-worded the improved form into something lexically unrelated,
        # but the student's erroneous utterance is near-identical (an article
        # added) → still recognised as the same mistake (k1) via `original`.
        m = ei.best_match("take this to settle the ache",
                          "I give a pain killer", "vocab", self.cands)
        self.assertEqual(m, "k1")

    def test_no_match_for_novel_error(self):
        self.assertIsNone(
            ei.best_match("Do you smoke or drink alcohol?",
                          "you smoke?", "history", self.cands)
        )

    def test_deterministic_no_crash_on_empty_candidates(self):
        self.assertIsNone(ei.best_match("anything", "anything", "x", []))

    def test_best_match_none_category(self):
        # Category is None, should still match based on text similarity
        m = ei.best_match("How long have you had the fever?",
                          "since when the fever", None, self.cands)  # type: ignore[arg-type]
        self.assertEqual(m, "k2")

    def test_best_match_corrupt_candidates(self):
        # Candidates missing keys or having None values
        corrupt_cands = [
            {"key": "k3"}, # missing everything else
            {"key": "k4", "corrected": None, "original": None, "category": None}, # keys exist but None
        ]
        self.assertIsNone(ei.best_match("anything", "anything", "grammar", corrupt_cands))


if __name__ == "__main__":
    unittest.main()
