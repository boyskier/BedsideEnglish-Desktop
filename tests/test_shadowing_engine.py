"""Tests for shadowing material generator (app/analysis/shadowing_engine.py)."""
import json
import unittest
from unittest.mock import MagicMock, patch

from app.analysis import shadowing_engine


class TestShadowingEngineStandard(unittest.TestCase):
    def test_everyday_domain_uses_non_medical_rewrite_prompt(self):
        transcript = [
            {"turn_index": 0, "role": "user", "text": "I want this beer."},
            {"turn_index": 1, "role": "patient", "text": "Sure."},
            {"turn_index": 2, "role": "user", "text": "And chips maybe."},
        ]
        with patch("app.analysis.shadowing_engine._call_llm", return_value="[]") as call:
            shadowing_engine.generate_shadowing_items(
                transcript, [], "gemini", domain="everyday",
            )
        prompt = call.call_args.args[0]
        self.assertIn("ordinary real-life conversation", prompt)
        self.assertNotIn("senior attending physician", prompt)

    def test_returns_empty_when_short_transcript(self):
        # Less than 2 user turns should return empty
        transcript = [{"role": "user", "text": "hello"}]
        self.assertEqual(shadowing_engine.generate_shadowing_items(transcript, []), [])

    def test_parses_json_wrapped_in_markdown_code_blocks(self):
        transcript = [
            {"role": "user", "text": "hello doctor", "turn_index": 0},
            {"role": "patient", "text": "hello", "turn_index": 1},
            {"role": "user", "text": "my chest hurts", "turn_index": 2},
        ]
        
        mock_response = (
            "```json\n"
            "[\n"
            "  {\n"
            '    "turn_index": 2,\n'
            '    "student_said": "my chest hurts",\n'
            '    "ideal_version": "I understand you have chest pain. Let me evaluate that.",\n'
            '    "why": "Attending tone."\n'
            "  }\n"
            "]\n"
            "```"
        )
        
        with patch("app.analysis.shadowing_engine._call_llm", return_value=mock_response):
            items = shadowing_engine.generate_shadowing_items(transcript, [], "claude")
            
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["turn_index"], 2)
        self.assertEqual(items[0]["ideal_version"], "I understand you have chest pain. Let me evaluate that.")


class TestShadowingEngineFailingEdgeCases(unittest.TestCase):
    """Intentionally failing tests to capture crash risks / lack of defensive programming."""

    def test_generate_shadowing_items_handles_none_transcript(self):
        # Passing None transcript should be handled gracefully and return [] (fails with TypeError in current code)
        items = shadowing_engine.generate_shadowing_items(None, [])  # type: ignore[arg-type]
        self.assertEqual(items, [])

    def test_generate_shadowing_items_handles_missing_keys_in_turns(self):
        # Passing a turn with missing 'text' should be handled gracefully and return [] (fails with KeyError in current code)
        transcript = [
            {"role": "user", "text": "hello doctor", "turn_index": 0},
            {"role": "user", "turn_index": 1}  # missing 'text'
        ]
        items = shadowing_engine.generate_shadowing_items(transcript, [])
        self.assertEqual(items, [])


if __name__ == "__main__":
    unittest.main()
