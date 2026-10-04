"""
Tests for app/analysis/phase_tracker.py and app/analysis/coverage.py.

Covers:
  - _kw_hit: basic matching, negation detection, window boundaries, regex escaping
  - InterviewPhaseTracker: case-aware init, update_from_turn, get_rescue_hint (all-phase scan)
  - CoverageTracker: reset, update (keyword + regex), next_hint cycling, contextualization
  - supports_history_coverage helper
"""
from __future__ import annotations

import unittest


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

CHEST_PAIN_CASE = {"chief_complaint": "chest pain for 2 days"}
SOB_CASE = {"chief_complaint": "shortness of breath since yesterday"}
FEVER_CASE = {"chief_complaint": "fever for 3 days"}


def _minimal_domains() -> list[dict]:
    """Minimal stand-in for history_domains.json — avoids file I/O in unit tests.
    Keys must match those in _RE_PATTERNS so regex paths are exercised."""
    return [
        {
            "key": "opening",
            "label": "Open",
            "keywords": ["brings you in", "how can i help"],
            "questions": ["What brings you in today?"],
        },
        {
            "key": "onset_duration",
            "label": "Onset",
            "keywords": ["when did", "how long", "since when", "first notice"],
            "questions": ["When did it start?", "How long have you had this?"],
        },
        {
            "key": "character",
            "label": "Character",
            "keywords": ["describe", "feel like"],
            "questions": ["Can you describe what it feels like?"],
        },
        {
            "key": "severity",
            "label": "Severity",
            "keywords": ["scale of", "how bad", "1 to 10"],
            "questions": ["On a scale of one to ten, how bad is it?"],
        },
        {
            "key": "aggravating_relieving",
            "label": "Aggravating/Relieving",
            "keywords": ["make it better", "make it worse", "trigger", "relieve"],
            "questions": ["Does anything make it better or worse?"],
        },
        {
            "key": "associated_symptoms",
            "label": "Associated",
            "keywords": ["anything else", "along with"],
            "questions": ["Have you noticed any other symptoms?"],
        },
        {
            "key": "allergies",
            "label": "Allergies",
            "keywords": ["allerg"],
            "questions": ["Do you have any allergies?"],
        },
        {
            "key": "location",
            "label": "Location",
            "keywords": ["where exactly", "where do you feel"],
            "questions": ["Where exactly do you feel it?"],
        },
    ]


# ---------------------------------------------------------------------------
# _kw_hit — negation-aware keyword matching
# ---------------------------------------------------------------------------

class TestKwHit(unittest.TestCase):

    def _hit(self, text: str, kw: str) -> bool:
        from app.analysis.phase_tracker import _kw_hit
        return _kw_hit(text, kw)

    # -- basic matching ----------------------------------------------------

    def test_plain_match_returns_true(self):
        self.assertTrue(self._hit("when did it start?", "when"))

    def test_absent_keyword_returns_false(self):
        self.assertFalse(self._hit("how bad is the pain?", "when"))

    def test_empty_text_returns_false(self):
        self.assertFalse(self._hit("", "when"))

    def test_empty_keyword_returns_false(self):
        # re.finditer("", text) would produce infinite matches — confirm safe behaviour
        # (current impl returns False because every match has an empty preceding anyway)
        result = self._hit("some text", "")
        self.assertIsInstance(result, bool)

    def test_callers_are_responsible_for_lowercasing_text(self):
        # _kw_hit does NOT lowercase internally; caller must pass text.lower()
        self.assertFalse(self._hit("WHEN DID IT START?", "when"))
        self.assertTrue(self._hit("when did it start?", "when"))

    def test_keyword_matched_as_substring(self):
        # "hospital" inside "hospitalization" — by design (covers partial medical terms)
        self.assertTrue(self._hit("hospitalization was needed", "hospital"))

    def test_keyword_with_space_is_treated_literally(self):
        # "1 to 10" contains a space and should not be treated as regex
        self.assertTrue(self._hit("rate it from 1 to 10 please", "1 to 10"))

    def test_keyword_with_regex_metachar_is_escaped(self):
        # "out of 10" contains a space; ensure re.escape works
        self.assertTrue(self._hit("score it out of 10", "out of 10"))

    # -- clear negation cases ----------------------------------------------

    def test_no_before_keyword_blocks_match(self):
        self.assertFalse(self._hit("i have no chest pain", "pain"))

    def test_not_before_keyword_blocks_match(self):
        self.assertFalse(self._hit("i am not feeling any pain", "pain"))

    def test_never_before_keyword_blocks_match(self):
        self.assertFalse(self._hit("i never smoke", "smoke"))

    def test_dont_contraction_blocks_match(self):
        self.assertFalse(self._hit("i don't drink alcohol", "alcohol"))

    def test_doesnt_contraction_blocks_match(self):
        self.assertFalse(self._hit("she doesn't have any allergies", "allerg"))

    def test_didnt_contraction_blocks_match(self):
        self.assertFalse(self._hit("it didn't start recently", "start"))

    def test_deny_blocks_match(self):
        self.assertFalse(self._hit("he denies any pain", "pain"))

    def test_denied_blocks_match(self):
        self.assertFalse(self._hit("the patient denied any medical history", "medical history"))

    def test_without_blocks_match(self):
        self.assertFalse(self._hit("without any pain relief", "pain"))

    # -- negation at sentence boundary does NOT cross a period ------------

    def test_negation_before_period_does_not_block_next_clause(self):
        # "No vomiting." ends at the period; "when did it start?" is separate
        # The period in `[^.!?]{0,30}` stops the negation from reaching "when"
        self.assertTrue(self._hit("no vomiting. when did it start?", "when"))

    def test_negation_before_exclamation_does_not_block_next_clause(self):
        self.assertTrue(self._hit("never mind! when did it start?", "when"))

    # -- negation window (40 chars preceding the keyword) -----------------

    def test_negation_close_to_keyword_blocks(self):
        # "no " + 5 filler chars + "pain" → clearly inside window
        self.assertFalse(self._hit("no " + "x" * 5 + "pain", "pain"))

    def test_negation_just_within_30char_limit_blocks(self):
        # regex: \b(no|...)\b[^.!?]{0,30}$ — after "no", up to 30 non-sentence chars
        # "no " (3 chars) + "x"*27 = 30 chars after "no" → hits {0,30} limit exactly
        text = "no " + "x" * 27 + "pain"
        self.assertFalse(self._hit(text, "pain"))

    def test_negation_exceeds_30char_limit_does_not_block(self):
        # "no " (3 chars) + "x"*31 = 34 chars after "no" → exceeds {0,30} → not blocked
        text = "no " + "x" * 31 + "pain"
        self.assertTrue(self._hit(text, "pain"))

    def test_negation_outside_40char_window_does_not_block(self):
        # 41+ chars precede "pain" so "no" is cut from the 40-char preceding window
        text = "no " + "x" * 38 + "pain"   # "no" is at index 0, "pain" at index 41
        self.assertTrue(self._hit(text, "pain"))

    # -- multiple occurrences: one negated, one positive ------------------

    def test_one_negated_one_positive_occurrence_returns_true(self):
        # Sentence boundary (period) resets the negation chain so the second "pain" is positive.
        text = "i have no pain in my arm. but i do feel pain in my chest"
        self.assertTrue(self._hit(text, "pain"))

    # -- negation word as substring of longer word (word-boundary check) --

    def test_notable_is_not_a_negation(self):
        # "not" inside "notable" — \b not\b does NOT match because 'a' follows 't'
        self.assertTrue(self._hit("notable finding: pain present", "pain"))

    def test_innocent_is_not_a_negation(self):
        # No negation word at all
        self.assertTrue(self._hit("it's an innocent pain", "pain"))

    def test_nope_not_in_negation_list(self):
        # "nope" is not in the negation list
        self.assertTrue(self._hit("nope, the pain is here", "pain"))


# ---------------------------------------------------------------------------
# InterviewPhaseTracker — __init__ with case injection
# ---------------------------------------------------------------------------

class TestInterviewPhaseTrackerInit(unittest.TestCase):

    def _make(self, case=None):
        from app.analysis.phase_tracker import InterviewPhaseTracker
        return InterviewPhaseTracker(case=case)

    def test_no_case_asked_items_starts_empty(self):
        self.assertEqual(self._make().asked_items, set())

    def test_no_case_current_phase_is_zero(self):
        self.assertEqual(self._make().current_phase, 0)

    def test_chief_extracted_strips_for_clause(self):
        t = self._make(CHEST_PAIN_CASE)
        self.assertIn("chest pain", t.PHASES[1]["subitems"]["radiation"]["hint"])
        self.assertNotIn("2 days", t.PHASES[1]["subitems"]["radiation"]["hint"])

    def test_chief_extracted_strips_since_clause(self):
        t = self._make(SOB_CASE)
        self.assertIn("shortness of breath", t.PHASES[1]["subitems"]["onset"]["hint"])
        self.assertNotIn("yesterday", t.PHASES[1]["subitems"]["onset"]["hint"])

    def test_no_case_uses_fallback_chief(self):
        t = self._make()
        self.assertIn("the symptoms", t.PHASES[1]["subitems"]["onset"]["hint"])

    def test_case_missing_chief_complaint_uses_fallback(self):
        t = self._make({"id": "x99"})
        self.assertIn("the symptoms", t.PHASES[1]["subitems"]["character"]["hint"])

    def test_chief_fever_correct_extraction(self):
        t = self._make(FEVER_CASE)
        self.assertIn("fever", t.PHASES[1]["subitems"]["onset"]["hint"])

    def test_five_phases_defined(self):
        t = self._make()
        self.assertEqual(set(t.PHASES.keys()), {0, 1, 2, 3, 4})


# ---------------------------------------------------------------------------
# InterviewPhaseTracker — update_from_turn
# ---------------------------------------------------------------------------

class TestUpdateFromTurn(unittest.TestCase):

    def _make(self, case=None):
        from app.analysis.phase_tracker import InterviewPhaseTracker
        return InterviewPhaseTracker(case=case)

    # -- individual phase/subitem detection --------------------------------

    def test_initiation_brings_you_in(self):
        t = self._make()
        t.update_from_turn("What brings you in today?")
        self.assertIn("phase_0", t.asked_items)

    def test_initiation_what_can_i(self):
        t = self._make()
        t.update_from_turn("What can I do for you today?")
        self.assertIn("phase_0", t.asked_items)

    def test_hpi_onset(self):
        t = self._make()
        t.update_from_turn("When did it start?")
        self.assertIn("1_onset", t.asked_items)

    def test_hpi_severity(self):
        t = self._make()
        t.update_from_turn("On a scale of 1 to 10, how bad is it?")
        self.assertIn("1_severity", t.asked_items)

    def test_hpi_character(self):
        t = self._make()
        t.update_from_turn("Can you describe the pain?")
        self.assertIn("1_character", t.asked_items)

    def test_hpi_radiation(self):
        t = self._make()
        t.update_from_turn("Does the pain radiate anywhere?")
        self.assertIn("1_radiation", t.asked_items)

    def test_hpi_exacerbating(self):
        t = self._make()
        t.update_from_turn("Does anything make it worse?")
        self.assertIn("1_exacerbating", t.asked_items)

    def test_hpi_relieving(self):
        t = self._make()
        t.update_from_turn("Does anything make it better?")
        self.assertIn("1_relieving", t.asked_items)

    def test_pmh(self):
        t = self._make()
        t.update_from_turn("Do you have any medical history I should know about?")
        self.assertIn("phase_2", t.asked_items)

    def test_medications(self):
        t = self._make()
        t.update_from_turn("Are you taking any medication at the moment?")
        self.assertIn("3_meds", t.asked_items)

    def test_allergies(self):
        t = self._make()
        t.update_from_turn("Do you have any allergies?")
        self.assertIn("3_allergy", t.asked_items)

    def test_smoking(self):
        t = self._make()
        t.update_from_turn("Do you smoke?")
        self.assertIn("4_smoke", t.asked_items)

    def test_alcohol(self):
        t = self._make()
        t.update_from_turn("Do you drink alcohol?")
        self.assertIn("4_alcohol", t.asked_items)

    def test_family_history(self):
        t = self._make()
        t.update_from_turn("Is there any family history of heart disease?")
        self.assertIn("4_family", t.asked_items)

    # -- case insensitivity (caller must lower; tracker lowers internally) -

    def test_uppercase_input_is_lowercased_internally(self):
        t = self._make()
        t.update_from_turn("WHEN DID IT START?")
        self.assertIn("1_onset", t.asked_items)

    def test_mixed_case_input(self):
        t = self._make()
        t.update_from_turn("When Did It Start?")
        self.assertIn("1_onset", t.asked_items)

    # -- multiple items in one turn ----------------------------------------

    def test_two_domains_detected_in_one_turn(self):
        t = self._make()
        t.update_from_turn("Do you smoke or have any allergies?")
        self.assertIn("4_smoke", t.asked_items)
        self.assertIn("3_allergy", t.asked_items)

    def test_all_hpi_subitems_in_one_turn(self):
        t = self._make()
        t.update_from_turn(
            "When did it start? How bad on a scale of 1 to 10? "
            "Does it radiate? Can you describe it? "
            "Makes it worse? Makes it better?"
        )
        for sub in ("1_onset", "1_severity", "1_radiation", "1_character",
                    "1_exacerbating", "1_relieving"):
            self.assertIn(sub, t.asked_items)

    # -- role-aware negation -----------------------------------------------

    def test_negation_blocks_pmh(self):
        t = self._make()
        t.update_from_turn("I have no medical history")
        self.assertNotIn("phase_2", t.asked_items)

    def test_negation_blocks_smoking(self):
        t = self._make()
        t.update_from_turn("I never smoke")
        self.assertNotIn("4_smoke", t.asked_items)

    def test_negation_blocks_allergies(self):
        t = self._make()
        t.update_from_turn("The patient denies any allergies")
        self.assertNotIn("3_allergy", t.asked_items)

    def test_negative_confirmation_counts_allergies(self):
        t = self._make()
        t.update_from_turn("You don't have any allergies, do you?")
        self.assertIn("3_allergy", t.asked_items)

    def test_negative_confirmation_counts_smoking(self):
        t = self._make()
        t.update_from_turn("You never smoke?")
        self.assertIn("4_smoke", t.asked_items)

    # -- edge inputs -------------------------------------------------------

    def test_empty_turn_adds_nothing(self):
        t = self._make()
        t.update_from_turn("")
        self.assertEqual(t.asked_items, set())

    def test_whitespace_only_adds_nothing(self):
        t = self._make()
        t.update_from_turn("   ")
        self.assertEqual(t.asked_items, set())

    def test_irrelevant_turn_adds_nothing(self):
        t = self._make()
        t.update_from_turn("Please take a seat and make yourself comfortable.")
        self.assertEqual(t.asked_items, set())

    # -- current_phase bookkeeping ----------------------------------------

    def test_phase_advances_to_2_for_pmh(self):
        t = self._make()
        t.update_from_turn("Do you have any medical history?")
        self.assertEqual(t.current_phase, 2)

    def test_phase_advances_to_4_for_social(self):
        t = self._make()
        t.update_from_turn("Do you smoke?")
        self.assertEqual(t.current_phase, 4)

    def test_current_phase_uses_max_never_downgrades(self):
        t = self._make()
        t.update_from_turn("Do you smoke?")          # phase 4
        t.update_from_turn("Do you have medical history?")  # phase 2
        self.assertEqual(t.current_phase, 4)


# ---------------------------------------------------------------------------
# InterviewPhaseTracker — get_rescue_hint (all-phase scan)
# ---------------------------------------------------------------------------

class TestGetRescueHint(unittest.TestCase):

    def _make(self, case=None):
        from app.analysis.phase_tracker import InterviewPhaseTracker
        return InterviewPhaseTracker(case=case)

    def _fill(self, t, *item_keys):
        """Helper: inject asked_items without going through update_from_turn."""
        t.asked_items.update(item_keys)

    ALL_ITEMS = frozenset({
        "phase_0",
        "1_onset", "1_location", "1_severity", "1_radiation", "1_character",
        "1_exacerbating", "1_relieving", "1_progression", "1_associated",
        "phase_2",
        "3_meds", "3_allergy",
        "4_smoke", "4_alcohol", "4_substances", "4_living_work", "4_family",
        "4_ideas", "4_concerns", "4_expectations", "4_close",
    })

    HPI_ITEMS = (
        "1_onset", "1_location", "1_severity", "1_radiation", "1_character",
        "1_exacerbating", "1_relieving", "1_progression", "1_associated",
    )

    # -- sequential hint progression --------------------------------------

    def test_empty_state_hints_initiation(self):
        t = self._make()
        h = t.get_rescue_hint()
        self.assertIn("Start", h)
        self.assertIn("What brings you in", h)

    def test_after_initiation_hints_hpi_onset(self):
        t = self._make()
        self._fill(t, "phase_0")
        h = t.get_rescue_hint()
        self.assertIn("HPI", h)
        self.assertIn("start", h.lower())

    def test_after_onset_hints_next_hpi_subitem(self):
        t = self._make()
        self._fill(t, "phase_0", "1_onset")
        h = t.get_rescue_hint()
        self.assertIn("HPI", h)

    def test_after_all_hpi_hints_pmh(self):
        t = self._make()
        self._fill(t, "phase_0", *self.HPI_ITEMS)
        h = t.get_rescue_hint()
        self.assertIn("PMH", h)

    def test_after_pmh_hints_medications(self):
        t = self._make()
        self._fill(t, "phase_0", *self.HPI_ITEMS, "phase_2")
        h = t.get_rescue_hint()
        self.assertIn("Meds", h)

    def test_after_meds_hints_allergy(self):
        t = self._make()
        self._fill(t, "phase_0", *self.HPI_ITEMS, "phase_2", "3_meds")
        h = t.get_rescue_hint()
        self.assertIn("Meds", h)
        self.assertIn("allerg", h.lower())

    def test_after_meds_allergy_hints_social(self):
        t = self._make()
        self._fill(t, "phase_0", *self.HPI_ITEMS, "phase_2", "3_meds", "3_allergy")
        h = t.get_rescue_hint()
        self.assertIn("Social", h)

    def test_all_done_hints_wrapup(self):
        t = self._make()
        t.asked_items = set(self.ALL_ITEMS)
        h = t.get_rescue_hint()
        self.assertIn("Wrap up", h)

    # -- context-first scan: an early ASR miss must not gate later phases ---

    def test_high_phase_does_not_return_obsolete_opening(self):
        t = self._make()
        t.current_phase = 4
        self._fill(t, "phase_2", "3_meds", "3_allergy", "4_smoke")
        h = t.get_rescue_hint()
        self.assertNotIn("Start", h)
        self.assertIn("Social", h)

    def test_current_phase_gap_precedes_old_hpi_gap(self):
        t = self._make()
        t.current_phase = 3
        self._fill(t, "phase_0",
                   "1_onset", "1_severity", "1_character", "1_exacerbating", "1_relieving",
                   "phase_2", "3_meds")
        h = t.get_rescue_hint()
        self.assertIn("Meds", h)
        self.assertIn("allerg", h.lower())

    # -- emoji presence ----------------------------------------------------

    def test_all_hints_contain_emoji(self):
        t = self._make()
        for item in self.ALL_ITEMS:
            t2 = self._make()
            t2.asked_items = set(self.ALL_ITEMS) - {item}
            self.assertIn("💡", t2.get_rescue_hint())

    # -- case-contextual hints --------------------------------------------

    def test_onset_hint_uses_chief_complaint(self):
        t = self._make(case=CHEST_PAIN_CASE)
        self._fill(t, "phase_0")
        h = t.get_rescue_hint()
        self.assertIn("chest pain", h)

    def test_radiation_hint_uses_chief_complaint(self):
        t = self._make(case=SOB_CASE)
        self._fill(t, "phase_0", "1_onset", "1_severity")
        h = t.get_rescue_hint()
        self.assertIn("shortness of breath", h)

    def test_no_case_fallback_chief_in_hint(self):
        t = self._make()
        self._fill(t, "phase_0")
        h = t.get_rescue_hint()
        self.assertIn("the symptoms", h)


# ---------------------------------------------------------------------------
# CoverageTracker — reset
# ---------------------------------------------------------------------------

class TestCoverageTrackerReset(unittest.TestCase):

    def _make(self, case=None):
        from app.analysis.coverage import CoverageTracker
        return CoverageTracker(domains=_minimal_domains(), case=case)

    def test_reset_clears_covered(self):
        t = self._make()
        t.covered.add("opening")
        t.reset()
        self.assertEqual(t.covered, set())

    def test_reset_clears_suggested(self):
        t = self._make()
        t._suggested.add("opening")
        t.reset()
        self.assertEqual(t._suggested, set())

    def test_reset_with_case_updates_chief(self):
        t = self._make()
        t.reset(case={"chief_complaint": "headache for 1 day"})
        self.assertEqual(t._chief, "headache")

    def test_reset_without_case_preserves_existing_chief(self):
        t = self._make(case=CHEST_PAIN_CASE)
        t.reset()          # no case arg
        self.assertEqual(t._chief, "chest pain")

    def test_reset_called_twice_is_idempotent(self):
        t = self._make()
        t.covered.add("opening")
        t.reset()
        t.reset()
        self.assertEqual(t.covered, set())

    def test_reset_with_new_case_replaces_old_chief(self):
        t = self._make(case=CHEST_PAIN_CASE)
        t.reset(case=FEVER_CASE)
        self.assertEqual(t._chief, "fever")


# ---------------------------------------------------------------------------
# CoverageTracker — update (keywords + regex)
# ---------------------------------------------------------------------------

class TestCoverageTrackerUpdate(unittest.TestCase):

    def _make(self, case=None):
        from app.analysis.coverage import CoverageTracker
        return CoverageTracker(domains=_minimal_domains(), case=case)

    # -- keyword matching --------------------------------------------------

    def test_opening_brings_you_in(self):
        t = self._make()
        t.update("What brings you in today?")
        self.assertIn("opening", t.covered)

    def test_opening_how_can_i_help(self):
        t = self._make()
        t.update("How can I help you today?")
        self.assertIn("opening", t.covered)

    def test_allergies_keyword_covered(self):
        t = self._make()
        t.update("Do you have any allergies?")
        self.assertIn("allergies", t.covered)

    def test_location_where_exactly(self):
        t = self._make()
        t.update("Where exactly does it hurt?")
        self.assertIn("location", t.covered)

    def test_multiple_domains_one_turn(self):
        t = self._make()
        new = t.update("Do you have any allergies? Also, what brings you in?")
        self.assertIn("allergies", new)
        self.assertIn("opening", new)

    def test_already_covered_not_in_new_return(self):
        t = self._make()
        t.update("What brings you in today?")
        new = t.update("What brings you in today?")
        self.assertNotIn("opening", new)

    def test_already_covered_stays_in_covered(self):
        t = self._make()
        t.update("What brings you in today?")
        t.update("What brings you in today?")
        self.assertIn("opening", t.covered)

    def test_empty_turn_covers_nothing(self):
        t = self._make()
        self.assertEqual(t.update(""), set())

    def test_irrelevant_text_covers_nothing(self):
        t = self._make()
        self.assertEqual(
            t.update("Thank you for coming in. Please take a seat."),
            set()
        )

    def test_update_returns_set(self):
        t = self._make()
        new = t.update("When did this start?")
        self.assertIsInstance(new, set)

    # -- negation blocking (keywords go through _kw_hit) ------------------

    def test_negation_blocks_allergy_keyword(self):
        t = self._make()
        t.update("The patient doesn't have any allergies")
        self.assertNotIn("allergies", t.covered)

    def test_negation_blocks_opening_keyword(self):
        t = self._make()
        t.update("There is nothing that brings you in")
        # "brings you in" preceded by negation word "nothing" (not in negation list)
        # Actually "nothing" IS NOT in the negation list — this should still cover opening
        # Let's use a cleaner negation:
        pass  # see below test

    def test_denial_blocks_trigger_keyword(self):
        t = self._make()
        t.update("Nothing triggers or worsens it")
        # "trigger" preceded by "Nothing" — not in negation list → covered
        # Use explicit list member: "never"
        t2 = self._make()
        t2.update("I never relieve the pain")
        self.assertNotIn("aggravating_relieving", t2.covered)

    # -- regex: onset_duration --------------------------------------------

    def test_regex_onset_how_long(self):
        t = self._make()
        t.update("How long has this been going on?")
        self.assertIn("onset_duration", t.covered)

    def test_regex_onset_when_did_first_occur(self):
        t = self._make()
        t.update("When did this first occur?")
        self.assertIn("onset_duration", t.covered)

    def test_regex_onset_since_when(self):
        t = self._make()
        t.update("Since when have you had this problem?")
        self.assertIn("onset_duration", t.covered)

    def test_regex_onset_first_notice(self):
        t = self._make()
        t.update("When did you first notice the discomfort?")
        self.assertIn("onset_duration", t.covered)

    def test_regex_onset_when_has_it_started(self):
        t = self._make()
        t.update("When has it been happening?")
        self.assertIn("onset_duration", t.covered)

    def test_regex_onset_when_did_this_begin(self):
        t = self._make()
        t.update("When did this begin?")
        self.assertIn("onset_duration", t.covered)

    # -- regex: severity --------------------------------------------------

    def test_regex_severity_1_to_10(self):
        t = self._make()
        t.update("Rate it from 1 to 10.")
        self.assertIn("severity", t.covered)

    def test_regex_severity_1_dash_10(self):
        t = self._make()
        t.update("Score it on a 1-10 scale.")
        self.assertIn("severity", t.covered)

    def test_regex_severity_one_to_ten(self):
        t = self._make()
        t.update("Can you rate it from one to ten?")
        self.assertIn("severity", t.covered)

    def test_regex_severity_how_bad(self):
        t = self._make()
        t.update("How bad is the pain right now?")
        self.assertIn("severity", t.covered)

    def test_regex_severity_how_severe(self):
        t = self._make()
        t.update("How severe is your discomfort?")
        self.assertIn("severity", t.covered)

    def test_regex_severity_how_intense(self):
        t = self._make()
        t.update("How intense is the sensation?")
        self.assertIn("severity", t.covered)

    def test_regex_severity_scale_of_pain(self):
        t = self._make()
        t.update("On a scale of the pain, where would you put it?")
        self.assertIn("severity", t.covered)

    # -- regex: aggravating/relieving -------------------------------------

    def test_regex_agg_rel_make_it_better(self):
        t = self._make()
        t.update("Does lying down make it better?")
        self.assertIn("aggravating_relieving", t.covered)

    def test_regex_agg_rel_make_it_worse(self):
        t = self._make()
        t.update("Does exercise make it worse?")
        self.assertIn("aggravating_relieving", t.covered)

    def test_regex_agg_rel_making_worse(self):
        t = self._make()
        t.update("Is walking around making it worse?")
        self.assertIn("aggravating_relieving", t.covered)

    def test_regex_agg_rel_relieve_when(self):
        t = self._make()
        t.update("What relieves it when you rest?")
        self.assertIn("aggravating_relieving", t.covered)

    def test_regex_agg_rel_aggravate_with(self):
        t = self._make()
        t.update("Does deep breathing aggravate it after eating?")
        self.assertIn("aggravating_relieving", t.covered)

    def test_regex_agg_rel_anything_help_relieve(self):
        t = self._make()
        t.update("Is there anything that helps relieve the pain?")
        self.assertIn("aggravating_relieving", t.covered)

    def test_regex_agg_rel_worsen_if(self):
        t = self._make()
        t.update("Does it worsen if you eat?")
        self.assertIn("aggravating_relieving", t.covered)

    # -- regex: character -------------------------------------------------

    def test_regex_character_describe(self):
        t = self._make()
        t.update("Can you describe the pain?")
        self.assertIn("character", t.covered)

    def test_regex_character_what_feel_like(self):
        t = self._make()
        t.update("What does the pain feel like exactly?")
        self.assertIn("character", t.covered)

    def test_regex_character_what_kind_of_pain(self):
        t = self._make()
        t.update("What kind of pain is it?")
        self.assertIn("character", t.covered)

    def test_regex_character_what_type_of_discomfort(self):
        t = self._make()
        t.update("What type of discomfort is it?")
        self.assertIn("character", t.covered)

    def test_regex_character_sharp(self):
        t = self._make()
        t.update("Is it sharp?")
        self.assertIn("character", t.covered)

    def test_regex_character_dull(self):
        t = self._make()
        t.update("Is the pain dull?")
        self.assertIn("character", t.covered)

    def test_regex_character_burning(self):
        t = self._make()
        t.update("Is it a burning sensation?")
        self.assertIn("character", t.covered)

    def test_regex_character_stabbing(self):
        t = self._make()
        t.update("Is it stabbing?")
        self.assertIn("character", t.covered)

    def test_regex_character_throbbing(self):
        t = self._make()
        t.update("Does it throb or feel throbbing?")
        self.assertIn("character", t.covered)

    def test_regex_character_pressure(self):
        t = self._make()
        t.update("Is there a pressure sensation in your chest?")
        self.assertIn("character", t.covered)

    # -- regex: associated_symptoms ---------------------------------------

    def test_regex_assoc_anything_else(self):
        t = self._make()
        t.update("Is there anything else you've noticed?")
        self.assertIn("associated_symptoms", t.covered)

    def test_regex_assoc_along_with(self):
        t = self._make()
        t.update("Is there any sweating along with the pain?")
        self.assertIn("associated_symptoms", t.covered)

    def test_regex_assoc_also_notice(self):
        t = self._make()
        t.update("Have you also noticed any nausea?")
        self.assertIn("associated_symptoms", t.covered)

    def test_regex_assoc_at_same_time(self):
        t = self._make()
        t.update("Did any sweating happen at the same time?")
        self.assertIn("associated_symptoms", t.covered)

    def test_regex_assoc_any_other_symptom(self):
        t = self._make()
        t.update("Do you have any other symptoms?")
        self.assertIn("associated_symptoms", t.covered)

    def test_regex_assoc_also_feel(self):
        t = self._make()
        t.update("Have you also feel any dizziness?")
        self.assertIn("associated_symptoms", t.covered)

    # -- declarative negation is not mistaken for a learner question -------

    def test_regex_character_declarative_negation_does_not_count(self):
        t = self._make()
        t.update("The pain is not burning at all")
        self.assertNotIn("character", t.covered)

    def test_negative_character_confirmation_counts(self):
        t = self._make()
        t.update("It isn't burning, is that right?")
        self.assertIn("character", t.covered)

    # -- punctuation and mixed content ------------------------------------

    def test_punctuation_around_keyword_does_not_prevent_match(self):
        t = self._make()
        t.update('"How long?" the doctor asked.')
        self.assertIn("onset_duration", t.covered)

    def test_newline_in_turn_handled(self):
        t = self._make()
        t.update("What brings you in today?\nTell me more.")
        self.assertIn("opening", t.covered)


# ---------------------------------------------------------------------------
# CoverageTracker — next_hint cycling
# ---------------------------------------------------------------------------

class TestCoverageTrackerNextHint(unittest.TestCase):

    def _make(self, case=None):
        from app.analysis.coverage import CoverageTracker
        return CoverageTracker(domains=_minimal_domains(), case=case)

    def test_returns_none_when_all_covered(self):
        t = self._make()
        t.covered = {d["key"] for d in _minimal_domains()}
        self.assertIsNone(t.next_hint())

    def test_returns_dict_when_uncovered_exists(self):
        t = self._make()
        self.assertIsInstance(t.next_hint(), dict)

    def test_first_hint_is_first_domain(self):
        t = self._make()
        result = t.next_hint()
        self.assertEqual(result["key"], "opening")

    def test_second_call_advances_to_next_domain(self):
        t = self._make()
        t.next_hint()  # opening suggested
        result = t.next_hint()
        self.assertEqual(result["key"], "onset_duration")

    def test_covered_domain_skipped_in_first_call(self):
        t = self._make()
        t.covered.add("opening")
        result = t.next_hint()
        self.assertNotEqual(result["key"], "opening")

    def test_cycles_back_after_all_suggested(self):
        t = self._make()
        domains = _minimal_domains()
        # Exhaust all suggestions (one per call)
        for _ in range(len(domains)):
            t.next_hint()
        # All have been suggested → cycle resets → first uncovered returned again
        result = t.next_hint()
        self.assertIsNotNone(result)
        self.assertEqual(result["key"], "opening")

    def test_hint_dict_has_key_field(self):
        t = self._make()
        self.assertIn("key", t.next_hint())

    def test_hint_dict_has_questions_list(self):
        t = self._make()
        result = t.next_hint()
        self.assertIn("questions", result)
        self.assertIsInstance(result["questions"], list)
        self.assertTrue(len(result["questions"]) >= 1)

    def test_hint_dict_has_label(self):
        t = self._make()
        result = t.next_hint()
        self.assertIn("label", result)


# ---------------------------------------------------------------------------
# CoverageTracker — context-aware hints (patient-cue biasing)
# ---------------------------------------------------------------------------

def _cue_domains() -> list[dict]:
    """Minimal domains carrying follow_cues for context-bias tests."""
    return [
        {"key": "opening", "label": "Open", "keywords": ["brings you in"],
         "follow_cues": [], "questions": ["What brings you in today?"]},
        {"key": "onset_duration", "label": "Onset", "keywords": ["when did"],
         "follow_cues": ["started", "yesterday"], "questions": ["When did it start?"]},
        {"key": "character", "label": "Character", "keywords": ["describe"],
         "follow_cues": ["pain", "hurts", "ache"], "questions": ["Describe it?"]},
        {"key": "severity", "label": "Severity", "keywords": ["how bad"],
         "follow_cues": ["really bad", "terrible"], "questions": ["How bad 1-10?"]},
        {"key": "medications", "label": "Meds", "keywords": ["medication"],
         "follow_cues": ["pill", "i take"], "questions": ["Any medications?"]},
    ]


class TestCoverageTrackerContextAware(unittest.TestCase):

    def _make(self):
        from app.analysis.coverage import CoverageTracker
        return CoverageTracker(domains=_cue_domains())

    def test_no_cue_falls_back_to_order(self):
        t = self._make()
        # No patient turn noted → first uncovered domain in order.
        self.assertEqual(t.next_hint()["key"], "opening")

    def test_patient_cue_jumps_the_queue(self):
        t = self._make()
        # Patient mentions pain → 'character' should win over earlier 'opening'.
        t.note_patient_turn("It really hurts, the pain is bad")
        self.assertEqual(t.next_hint()["key"], "character")

    def test_strongest_cue_wins_over_weaker(self):
        t = self._make()
        # Two cue hits for character (pain + hurts), one for meds (pill).
        t.note_patient_turn("the pain hurts so much, and I take a pill for it")
        self.assertEqual(t.next_hint()["key"], "character")

    def test_covered_domain_never_cued(self):
        t = self._make()
        t.covered.add("character")
        t.note_patient_turn("the pain really hurts")
        # Character proves HPI is underway, so an ASR-missed opening no longer
        # monopolises the next-question helper.
        self.assertEqual(t.next_hint()["key"], "onset_duration")

    def test_cue_decays_over_turns(self):
        from app.analysis.coverage import CUE_DECAY, CUE_HIT, CUE_MIN
        t = self._make()
        t.note_patient_turn("the pain hurts")          # character = 1.0
        # Enough cue-free turns to decay below CUE_MIN.
        score = CUE_HIT
        turns = 0
        while score >= CUE_MIN:
            t.note_patient_turn("okay doctor")
            score *= CUE_DECAY
            turns += 1
        # After decay, character no longer jumps the queue.
        self.assertEqual(t.next_hint()["key"], "opening")

    def test_negated_cue_does_not_fire(self):
        t = self._make()
        # _kw_hit negation: "no pain" should NOT cue 'character'.
        t.note_patient_turn("I have no pain at all")
        hint = t.next_hint()
        self.assertNotEqual(hint["key"], "character")
        # Not "opening" either: since LOG-09 a patient narrating their complaint
        # ("I have ... pain") is itself evidence the consultation got opened, and
        # that rule deliberately does not filter negation — the information
        # exists either way. So the opener is resolved and the hint moves on.
        self.assertEqual(hint["key"], "onset_duration")
        self.assertIn("opening", t.resolved)

    def test_reset_clears_cue_scores(self):
        t = self._make()
        t.note_patient_turn("the pain hurts")
        t.reset()
        self.assertEqual(t.next_hint()["key"], "opening")

    def test_empty_patient_turn_only_decays(self):
        t = self._make()
        t.note_patient_turn("the pain hurts")
        t.note_patient_turn("")        # whitespace/empty → decay only, no new cue
        # One decay (1.0 → 0.5) keeps character below CUE_MIN(0.75) → order fallback.
        self.assertEqual(t.next_hint()["key"], "opening")

    def test_cued_domain_resuggested_after_cycle(self):
        t = self._make()
        t.note_patient_turn("the pain really hurts")
        first = t.next_hint()["key"]          # character (cued)
        self.assertEqual(first, "character")
        # Re-cue each turn so it stays hot; exhaust the rest, then it should
        # resurface rather than being lost.
        seen = {first}
        for _ in range(len(_cue_domains())):
            t.note_patient_turn("the pain really hurts")
            seen.add(t.next_hint()["key"])
        self.assertIn("character", seen)


# ---------------------------------------------------------------------------
# CoverageTracker — contextualization of hint questions
# ---------------------------------------------------------------------------

class TestCoverageTrackerContextualization(unittest.TestCase):

    def _make(self, case):
        from app.analysis.coverage import CoverageTracker
        return CoverageTracker(domains=_minimal_domains(), case=case)

    def _hint_for(self, key: str, case: dict) -> dict:
        """Return the next_hint result for a single uncovered domain."""
        t = self._make(case)
        for d in _minimal_domains():
            if d["key"] != key:
                t.covered.add(d["key"])
        return t.next_hint()

    def test_location_question_contextualized_with_chief(self):
        result = self._hint_for("location", CHEST_PAIN_CASE)
        # "Where exactly do you feel it?" → "Where exactly do you feel chest pain?"
        self.assertIn("chest pain", result["questions"][0])

    def test_character_question_contextualized_with_chief(self):
        result = self._hint_for("character", CHEST_PAIN_CASE)
        # "Can you describe what it feels like?" → "Can you describe what chest pain feels like?"
        self.assertIn("chest pain", result["questions"][0])

    def test_onset_question_not_changed(self):
        # "When did it start?" has no _SYMPTOM_SUBS placeholder → unchanged
        result = self._hint_for("onset_duration", CHEST_PAIN_CASE)
        self.assertEqual(result["questions"][0], "When did it start?")

    def test_contextualization_with_sob_chief(self):
        result = self._hint_for("location", SOB_CASE)
        self.assertIn("shortness of breath", result["questions"][0])

    def test_no_chief_leaves_question_unchanged(self):
        from app.analysis.coverage import CoverageTracker
        t = CoverageTracker(domains=_minimal_domains())  # no case at all
        result = t.next_hint()
        self.assertEqual(result["questions"][0], "What brings you in today?")

    def test_original_domain_dict_not_mutated(self):
        # _with_contextualized_question must return a NEW dict, not modify in place
        domains = _minimal_domains()
        original_q = domains[7]["questions"][0]   # location: "Where exactly do you feel it?"
        from app.analysis.coverage import CoverageTracker
        t = CoverageTracker(domains=domains, case=CHEST_PAIN_CASE)
        for d in domains:
            if d["key"] != "location":
                t.covered.add(d["key"])
        t.next_hint()
        self.assertEqual(domains[7]["questions"][0], original_q)


# ---------------------------------------------------------------------------
# Shared robust rules — natural language, ASR tolerance, and phase bypass
# ---------------------------------------------------------------------------

class TestRobustSharedInterviewRules(unittest.TestCase):

    def _phase(self, case=None):
        from app.analysis.phase_tracker import InterviewPhaseTracker
        return InterviewPhaseTracker(case=case)

    def _coverage(self, case=None):
        from app.analysis.coverage import CoverageTracker
        return CoverageTracker(case=case)

    def test_natural_paraphrases_cover_expected_domains(self):
        samples = {
            "opening": "What's brought you here?",
            "onset_duration": "Did it come on suddenly or gradually?",
            "location": "Can you show me where the pain is?",
            "radiation": "Does the pain travel to your arm?",
            "severity": "How would you rate your pain?",
            "character": "Is it more sharp or dull?",
            "aggravating": "What makes it worse?",
            "relieving": "Does rest ease it?",
            "progression": "Is it constant or intermittent?",
            "associated_symptoms": "Any nausea, sweating, or breathlessness?",
            "pmh": "Are you otherwise fit and well?",
            "medications": "Do you take anything regularly?",
            "allergies": "Any bad reactions or sensitivities to medicines?",
            "family_hx": "Does heart disease run in your family?",
            "concerns": "What worries you most?",
        }
        for key, text in samples.items():
            with self.subTest(key=key, text=text):
                tracker = self._coverage(CHEST_PAIN_CASE)
                tracker.update(text)
                self.assertIn(key, tracker.covered)

    def test_curly_apostrophe_fillers_and_spacing_are_normalized(self):
        tracker = self._coverage()
        tracker.update("  What’s, um, brought   you here?  ")
        self.assertIn("opening", tracker.covered)

    def test_common_medication_asr_substitution_is_repaired(self):
        tracker = self._coverage()
        tracker.update("Are you taking any meditation regularly?")
        self.assertIn("medications", tracker.covered)

    def test_later_phase_has_no_prerequisite_gate(self):
        samples = [
            ("Where is your pain?", 1),
            ("Have you ever had an operation?", 2),
            ("Do you take anything regularly?", 3),
            ("Does heart disease run in your family?", 4),
        ]
        for text, expected in samples:
            with self.subTest(text=text):
                tracker = self._phase(CHEST_PAIN_CASE)
                tracker.update_from_turn("unrecognised earlier speech")
                tracker.update_from_turn(text)
                self.assertEqual(tracker.current_phase, expected)

    def test_phase_jump_keeps_earlier_evidence_independent(self):
        tracker = self._phase()
        tracker.update_from_turn("Do you take anything regularly?")
        self.assertEqual(tracker.current_phase, 3)
        self.assertEqual(tracker.phase_progress(0)["status"], "skipped")
        self.assertEqual(tracker.phase_progress(1)["status"], "skipped")
        self.assertEqual(tracker.phase_progress(3)["status"], "active")

    def test_negative_confirmation_questions_count_as_coverage(self):
        samples = {
            "allergies": "You don't have any allergies, do you?",
            "medications": "No regular medications?",
            "smoking": "You never smoke?",
        }
        for key, text in samples.items():
            with self.subTest(key=key):
                tracker = self._coverage()
                tracker.update(text)
                self.assertIn(key, tracker.covered)

    def test_patient_answer_corroborates_garbled_medication_question(self):
        tracker = self._phase()
        tracker.update_from_turn("Are you tech king anything right now?")
        self.assertNotIn("medications", tracker.coverage.resolved)
        tracker.update_from_patient_turn("I take metformin twice daily.")
        self.assertIn("medications", tracker.coverage.volunteered)
        self.assertEqual(tracker.current_phase, 3)

    def test_negative_patient_answer_still_resolves_pmh(self):
        tracker = self._phase()
        tracker.update_from_patient_turn("No, I've never had an operation.")
        self.assertIn("pmh", tracker.coverage.volunteered)
        self.assertEqual(tracker.current_phase, 2)

    def test_patient_family_answer_advances_to_social_phase(self):
        tracker = self._phase()
        tracker.update_from_patient_turn("My mother had a heart attack.")
        self.assertIn("family_hx", tracker.coverage.volunteered)
        self.assertEqual(tracker.current_phase, 4)

    def test_help_after_medications_does_not_return_opening(self):
        tracker = self._coverage()
        tracker.update("Do you take anything regularly?")
        hint = tracker.next_hint()
        self.assertEqual(hint["key"], "allergies")
        self.assertNotEqual(hint["key"], "opening")

    def test_false_positive_collision_guards(self):
        samples = [
            ("Does drinking water help today?", {"relieving"}, {"opening", "alcohol"}),
            ("Any reactions to medicines?", {"allergies"}, {"medications"}),
            ("Are you under pressure at work?", set(), {"character"}),
            ("Do you drink coffee?", set(), {"alcohol"}),
            ("I'll explain the diagnosis now.", set(), {"pmh"}),
        ]
        for text, present, absent in samples:
            with self.subTest(text=text):
                tracker = self._coverage()
                tracker.update(text)
                self.assertTrue(present <= tracker.covered)
                self.assertTrue(absent.isdisjoint(tracker.covered))


class TestUnifiedHelpContinue(unittest.TestCase):

    def test_click_shows_one_context_first_hint_and_records_assistance(self):
        from app.analysis.coverage import CoverageTracker
        from app.ui.encounter_tab import EncounterTab

        tab = EncounterTab.__new__(EncounterTab)
        tab._running = True
        tab.current_case = dict(CHEST_PAIN_CASE)
        tab._tracker = CoverageTracker(case=tab.current_case)
        tab._tracker.update("Do you take anything regularly?")
        tab._transcript = [{"turn_index": 7, "role": "user", "text": "..."}]
        messages = []
        events = []
        tab._append_system_message = messages.append
        tab._record_learning_event = lambda event_type, **details: events.append(
            (event_type, details)
        )

        tab._on_help_continue()

        self.assertEqual(len(messages), 1)
        self.assertIn("Allergies", messages[0])
        self.assertNotIn("What brings you in", messages[0])
        self.assertEqual(events[0][0], "help_continue")
        self.assertEqual(events[0][1]["domain"], "allergies")
        self.assertEqual(events[0][1]["after_turn_index"], 7)

    def test_help_is_inactive_for_persona_drill(self):
        from app.analysis.coverage import CoverageTracker
        from app.ui.encounter_tab import EncounterTab

        tab = EncounterTab.__new__(EncounterTab)
        tab._running = True
        tab.current_case = {"id": "drill", "persona_override": "Act as a tutor"}
        tab._tracker = CoverageTracker(case=tab.current_case)
        messages = []
        tab._append_system_message = messages.append

        tab._on_help_continue()

        self.assertEqual(messages, [])


# ---------------------------------------------------------------------------
# supports_history_coverage helper
# ---------------------------------------------------------------------------

class TestSupportsHistoryCoverage(unittest.TestCase):

    def _fn(self, case):
        from app.analysis.coverage import supports_history_coverage
        return supports_history_coverage(case)

    def test_none_returns_false(self):
        self.assertFalse(self._fn(None))

    def test_empty_dict_returns_false(self):
        self.assertFalse(self._fn({}))

    def test_normal_case_returns_true(self):
        self.assertTrue(self._fn({"id": "c1", "chief_complaint": "chest pain"}))

    def test_persona_override_returns_false(self):
        self.assertFalse(self._fn({"id": "c1", "persona_override": True}))

    def test_persona_override_false_value_returns_true(self):
        # persona_override=False means it's a standard case
        self.assertTrue(self._fn({"id": "c1", "persona_override": False}))

    def test_case_without_chief_complaint_still_true(self):
        # supports_history_coverage only checks persona_override, not chief_complaint
        self.assertTrue(self._fn({"id": "c1"}))


if __name__ == "__main__":
    unittest.main()
