"""
Bug-hunt tests for MedVoiceTrainer.

Each test targets a specific latent bug documented in the comments below.
All tests are written to FAIL on the current implementation and PASS once
the corresponding bug is fixed.  Application source code must NOT be changed
as part of this file.
"""
import json
import sys
import unittest
from unittest.mock import MagicMock, patch


# ---------------------------------------------------------------------------
# Bug #1 - srs_engine.update_after_review: loop aborted by a bare `raise`
#
# File: app/analysis/srs_engine.py  line ~82
# Pattern: Loop-Breaking Exception (Taxonomy 1)
#
# When `t` is not a dict the code executes:
#     raise ValueError("Abort loop")
# inside the for-loop, still inside the outer `try` block, so the ValueError
# is caught by `except Exception: pass` and the entire remaining loop is
# silently skipped - every subsequent valid target is never processed.
#
# DESIRED BEHAVIOUR: a single malformed item is skipped; valid items that come
# after it are still processed and `queries.update_error_item_review` is
# called for each valid one.
# ---------------------------------------------------------------------------
class TestSRSEngineUpdateAfterReview(unittest.TestCase):

    def _make_targets(self):
        return [
            {"key": "key_a", "corrected": "I will prescribe"},
            "NOT_A_DICT",
            {"key": "key_b", "corrected": "The patient reports"},
            {"key": "key_c", "corrected": "Please be seated"},
        ]

    def _make_results(self):
        return [
            {"item": 'used the improved form: "I will prescribe"', "met": True},
            None,
            {"item": 'used the improved form: "The patient reports"', "met": True},
            {"item": 'used the improved form: "Please be seated"', "met": True},
        ]

    def test_valid_targets_after_bad_item_are_all_updated(self):
        """
        BUG: update_after_review raises ValueError for the bad item which is
        caught by `except Exception: pass`, aborting the loop.  key_b and
        key_c are never passed to queries.update_error_item_review.

        DESIRED: key_a, key_b and key_c are all updated; the bad string is
        skipped gracefully and the loop continues.
        """
        from app.analysis import srs_engine

        updated_keys = []

        mock_queries = MagicMock()
        mock_queries.update_error_item_review.side_effect = (
            lambda key, met: updated_keys.append(key)
        )

        with patch.dict(sys.modules, {"app.db.queries": mock_queries}):
            import importlib
            importlib.reload(srs_engine)
            srs_engine.update_after_review(
                self._make_results(), self._make_targets()
            )

        self.assertIn(
            "key_a", updated_keys,
            "key_a (before the bad item) was never updated",
        )
        self.assertIn(
            "key_b", updated_keys,
            "BUG: key_b (after the bad item) was silently skipped",
        )
        self.assertIn(
            "key_c", updated_keys,
            "BUG: key_c (after the bad item) was silently skipped",
        )


# ---------------------------------------------------------------------------
# Bug #2 - shadowing_engine.generate_shadowing_items: early return on any
#           single malformed turn aborts processing of the whole transcript.
#
# File: app/analysis/shadowing_engine.py  lines ~64-78
# Pattern: Loop-Breaking Exception (Taxonomy 1)
#
# The first loop over `transcript` returns [] immediately if any turn:
#   - is a user turn missing a "text" key  (line 65)
#   - is not a dict                         (line 74)
#   - has role or text == None              (lines 77-78)
# A single bad turn poisons the entire batch.
#
# DESIRED BEHAVIOUR: malformed turns are skipped; the function still attempts
# to generate shadowing items from the remaining valid turns.
# ---------------------------------------------------------------------------
class TestShadowingEngineSkipsBadTurns(unittest.TestCase):

    def _make_transcript(self):
        return [
            {"turn_index": 0, "role": "patient",
             "text": "Hello, doctor, I have chest pain."},
            {"turn_index": 1, "role": "user",
             "text": "How long have you had this pain?"},
            {"turn_index": 2, "role": "user"},
            {"turn_index": 3, "role": "patient",
             "text": "About three days now."},
            {"turn_index": 4, "role": "user",
             "text": "Is the pain radiating anywhere?"},
            {"turn_index": 5, "role": "user",
             "text": "Any shortness of breath?"},
        ]

    def test_malformed_turn_does_not_abort_shadowing(self):
        """
        BUG: the first user turn that lacks 'text' causes `return []` at line
        65, so the function never calls the LLM and returns an empty list even
        though there are plenty of valid user turns.

        DESIRED: skip the bad turn, keep going, and call the LLM with the
        valid turns so shadowing items can be generated.
        """
        from app.analysis import shadowing_engine

        llm_was_called = []
        fake_response = json.dumps([
            {
                "turn_index": 1,
                "student_said": "How long have you had this pain?",
                "ideal_version": "How long have you been experiencing this pain?",
                "why": "More natural phrasing.",
            }
        ])

        with patch.object(shadowing_engine, "_call_llm", return_value=fake_response) as mock_llm:
            result = shadowing_engine.generate_shadowing_items(
                transcript=self._make_transcript(),
                corrections=[],
                feedback_backend="claude",
            )
            llm_was_called.append(mock_llm.called)

        self.assertTrue(
            llm_was_called[0],
            "BUG: _call_llm was never called - the function returned early "
            "because of the single malformed turn.",
        )
        self.assertIsInstance(result, list)
        self.assertGreater(
            len(result), 0,
            "BUG: generate_shadowing_items returned [] despite valid turns being present.",
        )


# ---------------------------------------------------------------------------
# Bug #3 - youtube.fetch_transcript: transcript snippets assumed to be dicts
#
# File: app/utils/youtube.py  line 62
# Pattern: Unsafe Dynamic Type Assertion (Taxonomy 2)
#
#   return " ".join(snippet.get("text", "") for snippet in transcript)
#
# The youtube-transcript-api v0.7+ returns snippet objects, not dicts.
# When `snippet` is an object without .get(), this raises AttributeError.
#
# DESIRED BEHAVIOUR: handle both dict-style and attribute-style snippets.
# ---------------------------------------------------------------------------
class TestYouTubeFetchTranscriptSnippetType(unittest.TestCase):

    def _make_object_snippet(self, text_value):
        obj = MagicMock(spec=[])
        obj.text = text_value
        return obj

    def test_fetch_transcript_handles_object_snippets(self):
        """
        BUG: snippet.get("text", "") raises AttributeError when snippets
        are attribute-style objects (as returned by the modern SDK).

        DESIRED: the function returns the transcript text regardless of whether
        snippets are dicts or objects.
        """
        from app.utils import youtube

        object_snippets = [
            self._make_object_snippet("Hello doctor"),
            self._make_object_snippet("I have chest pain"),
        ]

        mock_api = MagicMock()
        mock_api.fetch.return_value = object_snippets

        with patch.object(youtube, "_api", mock_api):
            try:
                result = youtube.fetch_transcript("dQw4w9WgXcQ", lang_mode="en")
            except AttributeError as exc:
                self.fail(
                    f"BUG: fetch_transcript raised AttributeError because it assumes "
                    f"snippets are dicts: {exc}"
                )

        self.assertIn("Hello doctor", result)
        self.assertIn("chest pain", result)


# ---------------------------------------------------------------------------
# Bug #4 - cost_tracker: None and string duration_seconds crash the
#           multiplication in compute_gemini_voice_cost and
#           compute_openai_voice_cost.
#
# File: app/analysis/cost_tracker.py  lines ~139, ~149
# Pattern: Unsafe Dynamic Type Assertion / Silent None Propagation (2, 5)
#
#   input_tokens = duration_seconds * GEMINI_AUDIO_SECONDS_TO_TOKENS
#
# If duration_seconds is None (DB read before session finalized) this
# raises TypeError. A string '120' from a DB column also raises TypeError.
# ---------------------------------------------------------------------------
class TestCostTrackerNoneDuration(unittest.TestCase):

    def test_compute_gemini_voice_cost_none_duration(self):
        """
        BUG: passing None for duration_seconds raises TypeError instead of
        returning a $0.00 cost estimate.
        """
        from app.analysis.cost_tracker import compute_gemini_voice_cost

        try:
            cost = compute_gemini_voice_cost(None, output_chars=500)
        except TypeError as exc:
            self.fail(
                f"BUG: compute_gemini_voice_cost(None, 500) raised TypeError: {exc}"
            )
        self.assertEqual(cost, 0.0,
                         "Expected $0.00 for None duration, got non-zero cost")

    def test_compute_openai_voice_cost_none_duration(self):
        """
        BUG: same None-duration crash in compute_openai_voice_cost.
        """
        from app.analysis.cost_tracker import compute_openai_voice_cost

        try:
            cost = compute_openai_voice_cost(None, output_chars=500)
        except TypeError as exc:
            self.fail(
                f"BUG: compute_openai_voice_cost(None, 500) raised TypeError: {exc}"
            )
        self.assertEqual(cost, 0.0,
                         "Expected $0.00 for None duration, got non-zero cost")

    def test_compute_gemini_voice_cost_string_duration(self):
        """
        BUG: DB rows can return duration_seconds as a string '120'.
        duration_str * int raises TypeError.

        DESIRED: coerce to int and return a positive cost.
        """
        from app.analysis.cost_tracker import compute_gemini_voice_cost

        try:
            cost = compute_gemini_voice_cost("120", output_chars=500)
        except TypeError as exc:
            self.fail(
                f"BUG: compute_gemini_voice_cost('120', 500) raised TypeError: {exc}"
            )
        self.assertGreater(cost, 0.0)


# ---------------------------------------------------------------------------
# Bug #4b - cost_tracker.build_report_from_session: string duration_seconds
#           propagates into the voice-cost multiplication and crashes.
# ---------------------------------------------------------------------------
class TestBuildReportStringDuration(unittest.TestCase):

    def _minimal_session(self, duration):
        return {
            "id": 1,
            "created_at": "2025-01-01T00:00:00",
            "mode": "encounter",
            "case_name": "test",
            "voice_backend": "gemini",
            "duration_seconds": duration,
            "raw_transcript": "[]",
            "raw_case_json": "{}",
            "raw_eval_json": "{}",
            "raw_claude_response": None,
        }

    def test_build_report_string_duration_does_not_crash(self):
        """
        BUG: a session dict with duration_seconds='120' (string from DB)
        reaches '120' * 32 and raises TypeError.
        """
        from app.analysis.cost_tracker import build_report_from_session

        session = self._minimal_session("120")
        try:
            report = build_report_from_session(
                session,
                analysis_provider="gemini",
                analysis_usage={"input_tokens": 100, "output_tokens": 50, "cached_tokens": 0},
            )
        except TypeError as exc:
            self.fail(
                f"BUG: build_report_from_session crashed with a string duration: {exc}"
            )
        self.assertGreaterEqual(report.voice_audio_seconds, 0)


# ---------------------------------------------------------------------------
# Bug #5 - analysis_providers._call_claude: IndexError on empty content list
#
# File: app/analysis/analysis_providers.py  line 87
# Pattern: Unsafe API Payload and Key Access (Taxonomy 4)
#
#   raw_text = message.content[0].text.strip()
#
# If the API response has an empty content list (safety block, billing block)
# this raises IndexError.
#
# DESIRED BEHAVIOUR: raise a descriptive ValueError so the UI shows an
# actionable message rather than an IndexError traceback.
# ---------------------------------------------------------------------------
class TestCallClaudeEmptyContent(unittest.TestCase):

    def _make_empty_content_message(self):
        msg = MagicMock()
        msg.content = []
        msg.usage = MagicMock()
        msg.usage.input_tokens = 100
        msg.usage.output_tokens = 0
        msg.usage.cache_read_input_tokens = 0
        return msg

    def test_empty_content_list_raises_value_error_not_index_error(self):
        """
        BUG: when message.content is an empty list, line 87 raises IndexError.

        DESIRED: a descriptive ValueError (not IndexError) so the caller's
        `except ValueError: raise` path surfaces it cleanly.
        """
        import os
        from app.analysis import analysis_providers

        mock_anthropic = MagicMock()
        mock_client_instance = MagicMock()
        mock_client_instance.messages.create.return_value = (
            self._make_empty_content_message()
        )
        mock_anthropic.Anthropic.return_value = mock_client_instance

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            with patch.dict(sys.modules, {"anthropic": mock_anthropic}):
                try:
                    analysis_providers._call_claude("some prompt")
                    self.fail(
                        "Expected an exception for empty content list, but none was raised."
                    )
                except IndexError:
                    self.fail(
                        "BUG: _call_claude raised IndexError (message.content[0]) "
                        "instead of a descriptive ValueError."
                    )
                except (ValueError, RuntimeError):
                    pass  # DESIRED: a descriptive error, not a raw IndexError


# ---------------------------------------------------------------------------
# Bug #6 - review_builder.prepare_targets: NameError when the `queries`
#           fallback path references an unbound name.
#
# File: app/analysis/review_builder.py  lines 87-98
# Pattern: Silent None Propagation (Taxonomy 5)
#
#   try:
#       from app.db import queries        # import OK
#       due = queries.get_due_error_items(...)   # raises -> caught
#   except Exception:
#       pass                              # queries IS bound but both calls fail
#   sessions = queries.list_sessions(...)  # also raises - NOT guarded
#
# If list_sessions also fails the exception propagates to the UI.
# ---------------------------------------------------------------------------
class TestPrepareTargetsQueriesNameError(unittest.TestCase):

    def test_prepare_targets_does_not_raise_on_db_failure(self):
        """
        BUG: prepare_targets calls queries.list_sessions() outside the try/except
        that guards get_due_error_items. When list_sessions raises, the exception
        propagates uncaught to the UI.

        DESIRED: prepare_targets returns a (possibly empty) list even when every
        DB call fails.
        """
        from app.analysis import review_builder
        import importlib

        broken_queries = MagicMock()
        broken_queries.get_due_error_items.side_effect = RuntimeError("DB gone")
        broken_queries.get_all_active_error_items.side_effect = RuntimeError("DB gone")
        broken_queries.list_sessions.side_effect = RuntimeError("DB gone")

        with patch.dict(sys.modules, {
            "app.db.queries": broken_queries,
            "app.db": MagicMock(queries=broken_queries),
        }):
            importlib.reload(review_builder)
            try:
                result = review_builder.prepare_targets()
            except (NameError, RuntimeError, Exception) as exc:
                self.fail(
                    f"BUG: prepare_targets raised {type(exc).__name__} instead of "
                    f"returning an empty list when all DB calls fail: {exc}"
                )

        self.assertIsInstance(result, list,
                              "prepare_targets should always return a list")


# ---------------------------------------------------------------------------
# Bug #7 - youtube.extract_video_id: None input crashes on .strip()
#
# File: app/utils/youtube.py  line 7
# Pattern: Silent None Propagation (Taxonomy 5)
#
#   def extract_video_id(url: str) -> str | None:
#       url = url.strip()   # AttributeError if url is None
#
# DESIRED BEHAVIOUR: return None gracefully when url is None or not a string.
# ---------------------------------------------------------------------------
class TestExtractVideoIdNoneInput(unittest.TestCase):

    def test_none_url_returns_none_not_attribute_error(self):
        """
        BUG: extract_video_id(None) raises AttributeError.
        DESIRED: return None gracefully.
        """
        from app.utils.youtube import extract_video_id

        try:
            result = extract_video_id(None)
        except AttributeError as exc:
            self.fail(
                f"BUG: extract_video_id(None) raised AttributeError: {exc}"
            )
        self.assertIsNone(result,
                          "extract_video_id(None) should return None")

    def test_empty_string_url_returns_none(self):
        """Whitespace-only or empty strings should return None without crashing."""
        from app.utils.youtube import extract_video_id

        self.assertIsNone(extract_video_id(""))
        self.assertIsNone(extract_video_id("   "))


# ---------------------------------------------------------------------------
# Bug #8 - fluency_metrics.add_wpm: None duration_seconds causes TypeError
#
# File: app/analysis/fluency_metrics.py  line 135
# Pattern: Silent None Propagation (Taxonomy 5)
#
#   if (metrics.get("words_per_minute") is None
#           and duration_seconds > 0        ← TypeError when duration is None
#           ...):
#
# The UI passes `duration_seconds` from the session dict which can be None
# before the session row is finalized. Python 3 raises:
#   TypeError: '>' not supported between instances of 'NoneType' and 'int'
#
# DESIRED BEHAVIOUR: treat None (and any non-numeric value) the same as 0 —
# skip the WPM injection gracefully instead of crashing.
# ---------------------------------------------------------------------------
class TestAddWpmNoneDuration(unittest.TestCase):

    def test_none_duration_does_not_crash(self):
        """
        BUG: add_wpm({...}, None) raises TypeError because `None > 0` is
        invalid in Python 3.

        DESIRED: return the metrics dict unchanged when duration is None.
        """
        from app.analysis.fluency_metrics import add_wpm

        metrics = {"words_per_minute": None, "user_word_count": 100}
        try:
            result = add_wpm(metrics, None)
        except TypeError as exc:
            self.fail(
                f"BUG: add_wpm(metrics, None) raised TypeError: {exc}"
            )
        # words_per_minute should remain None (no duration → no computation)
        self.assertIsNone(
            result.get("words_per_minute"),
            "add_wpm should not inject WPM when duration is None",
        )

    def test_string_duration_does_not_crash(self):
        """
        BUG: add_wpm({...}, '120') raises TypeError on '120' > 0.

        DESIRED: coerce to int and compute a valid WPM.
        """
        from app.analysis.fluency_metrics import add_wpm

        metrics = {"words_per_minute": None, "user_word_count": 120}
        try:
            result = add_wpm(metrics, "120")
        except TypeError as exc:
            self.fail(
                f"BUG: add_wpm(metrics, '120') raised TypeError: {exc}"
            )
        # If the implementation coerces the string, WPM should be positive.
        # If it safely skips, it should not crash. Either way no exception.


# ---------------------------------------------------------------------------
# Bug #9 - fluency_metrics.fluency_grade: zero filler_rate (0.0) is falsy,
#           so `or` silently falls back to filler_density=100 and the
#           student with PERFECT filler control is rated "Needs Work".
#
# File: app/analysis/fluency_metrics.py  line 150
# Pattern: Unsafe Dynamic Type Assertion (Taxonomy 2)
#
#   filler = metrics.get("filler_rate") or metrics.get("filler_density", 100)
#
# When `filler_rate` is exactly 0.0 (no filler words at all — the best
# possible score), Python's truthiness treats it as falsy and falls through
# to `filler_density`. If `filler_density` is absent the default 100 is used,
# making the grade "Needs Work" for a student who used zero fillers.
#
# DESIRED BEHAVIOUR: use filler_rate=0.0 as-is; only fall back when the key
# is genuinely absent (i.e. returns None).
# ---------------------------------------------------------------------------
class TestFluencyGradeZeroFillerRate(unittest.TestCase):

    def test_zero_filler_rate_does_not_fall_back_to_hundred(self):
        """
        BUG: fluency_grade({'words_per_minute': 120, 'filler_rate': 0.0})
        internally computes `filler = 0.0 or 100` = 100 and returns
        "Needs Work" for a student with perfect filler control.

        DESIRED: filler_rate=0.0 means zero fillers; the grade should be
        "Fluent" (wpm >= 110, filler <= 5).
        """
        from app.analysis.fluency_metrics import fluency_grade

        metrics = {"words_per_minute": 120.0, "filler_rate": 0.0}
        label, _ = fluency_grade(metrics)
        self.assertEqual(
            label,
            "Fluent",
            "BUG: fluency_grade returned 'Needs Work' for 120 WPM / 0.0 filler rate "
            "because 0.0 is falsy and the `or` fallback set filler to 100.",
        )

    def test_zero_filler_rate_developing_grade(self):
        """
        BUG: A student at 90 WPM with 0.0 filler rate should get 'Developing'
        (wpm >= 80, filler <= 10) but instead gets 'Needs Work'.
        """
        from app.analysis.fluency_metrics import fluency_grade

        metrics = {"words_per_minute": 90.0, "filler_rate": 0.0}
        label, _ = fluency_grade(metrics)
        self.assertIn(
            label,
            ("Fluent", "Developing"),
            "BUG: fluency_grade returned 'Needs Work' for 90 WPM / 0.0 filler rate "
            "because 0.0 filler_rate was treated as absent and defaulted to 100.",
        )


# ---------------------------------------------------------------------------
# Bug #10 - shadowing_engine._call_llm (Claude branch): IndexError when
#            the API returns an empty content list.
#
# File: app/analysis/shadowing_engine.py  line 133
# Pattern: Unsafe API Payload and Key Access (Taxonomy 4)
#
#   return msg.content[0].text
#
# If the Anthropic API returns a safety block, a billing error, or any other
# condition that results in an empty `content` list, this line raises
# `IndexError: list index out of range`. The outer `except Exception: return []`
# in `generate_shadowing_items` catches it, but for unit-level robustness and
# consistency with the identical fix already applied to analysis_providers
# (Bug #5), `_call_llm` should raise a descriptive error (or return "")
# rather than an IndexError.
#
# DESIRED BEHAVIOUR: when msg.content is empty, return an empty string or
# raise a descriptive ValueError — never IndexError.
# ---------------------------------------------------------------------------
class TestShadowingEngineLLMEmptyContent(unittest.TestCase):

    def _make_empty_content_message(self):
        msg = MagicMock()
        msg.content = []
        return msg

    def test_call_llm_claude_empty_content_raises_no_index_error(self):
        """
        BUG: _call_llm('prompt', 'claude') raises IndexError when
        msg.content is an empty list (safety/billing block).

        DESIRED: either return "" or raise a descriptive ValueError —
        not a raw IndexError that has no actionable meaning to the caller.
        """
        import os
        from app.analysis import shadowing_engine
        import importlib

        mock_anthropic = MagicMock()
        mock_client = MagicMock()
        mock_client.messages.create.return_value = self._make_empty_content_message()
        mock_anthropic.Anthropic.return_value = mock_client

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            with patch.dict(sys.modules, {"anthropic": mock_anthropic}):
                importlib.reload(shadowing_engine)
                try:
                    result = shadowing_engine._call_llm("some prompt", "claude")
                    # If it returns gracefully (empty string is acceptable)
                    self.assertIsInstance(
                        result, str,
                        "_call_llm should return a string, not crash",
                    )
                except IndexError:
                    self.fail(
                        "BUG: _call_llm raised IndexError because msg.content[0] "
                        "was accessed on an empty content list (safety/billing block). "
                        "A descriptive ValueError or empty string is expected instead."
                    )
                except (ValueError, RuntimeError):
                    pass  # A descriptive error is acceptable


if __name__ == "__main__":
    unittest.main()

