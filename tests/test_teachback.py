"""Tests for the Lecture Teach-back engine (personas, condensing, case building)."""
import json
import unittest
from unittest.mock import patch

from app.analysis import teachback
from app.analysis.prompt_builder import build_patient_prompt


SAMPLE_PERSONA = {
    "id": "teachback_test",
    "name": "Test Listener",
    "description": "test",
    "coaching_mode": True,
    "kickoff_text": "Ask them to begin.",
    "persona_template": "You listen to a lecture about: {material} -- end.",
}


class TestLoadPersonas(unittest.TestCase):
    def test_loads_shipped_personas(self):
        personas = teachback.load_personas()
        self.assertGreaterEqual(len(personas), 3)
        for p in personas:
            self.assertIn("persona_template", p)
            self.assertIn("{material}", p["persona_template"])
            self.assertTrue(p.get("name"))
            self.assertTrue(p.get("kickoff_text"))

    def test_sorted_by_name(self):
        names = [p["name"] for p in teachback.load_personas()]
        self.assertEqual(names, sorted(names))


class TestBuildTeachbackCase(unittest.TestCase):
    def test_material_substituted_into_persona(self):
        case = teachback.build_teachback_case(SAMPLE_PERSONA, "the Krebs cycle")
        self.assertIn("the Krebs cycle", case["persona_override"])
        self.assertNotIn("{material}", case["persona_override"])

    def test_material_with_braces_is_safe(self):
        case = teachback.build_teachback_case(SAMPLE_PERSONA, "set {a, b} and {c}")
        self.assertIn("set {a, b} and {c}", case["persona_override"])

    def test_case_fields(self):
        case = teachback.build_teachback_case(SAMPLE_PERSONA, "topic")
        self.assertEqual(case["id"], "teachback_test")
        self.assertEqual(case["eval_template"], "teachback")
        self.assertTrue(case["coaching_mode"])
        self.assertEqual(case["kickoff_text"], "Ask them to begin.")
        self.assertEqual(case["lecture_material"], "topic")
        self.assertTrue(case["phrase_categories"])

    def test_material_capped(self):
        case = teachback.build_teachback_case(SAMPLE_PERSONA, "x" * 50_000)
        self.assertLessEqual(len(case["lecture_material"]), teachback.MAX_MATERIAL_CHARS)

    def test_compatible_with_build_patient_prompt(self):
        case = teachback.build_teachback_case(SAMPLE_PERSONA, "renal physiology")
        prompt = build_patient_prompt(case)
        self.assertIn("renal physiology", prompt)
        self.assertIn("COACHING MODE", prompt)  # coaching addendum applied

    def test_non_coaching_persona_gets_no_addendum(self):
        persona = dict(SAMPLE_PERSONA, coaching_mode=False)
        prompt = build_patient_prompt(teachback.build_teachback_case(persona, "m"))
        self.assertNotIn("COACHING MODE", prompt)


class TestEval(unittest.TestCase):
    def test_teachback_eval_loads(self):
        ev = teachback.load_teachback_eval()
        self.assertIsNotNone(ev)
        self.assertIn("summary", ev["output_sections"])
        self.assertEqual(ev.get("learner_level"), "preclinical")


class TestClipboardPrompt(unittest.TestCase):
    def test_contains_instructions_and_material(self):
        prompt = teachback.build_clipboard_prompt("My lecture text.")
        self.assertIn("LECTURE MATERIAL:", prompt)
        self.assertIn("My lecture text.", prompt)
        self.assertIn("LIKELY EXAM QUESTIONS", prompt)


class TestCondenseViaApi(unittest.TestCase):
    @patch("app.analysis.analysis_providers.call_analysis")
    @patch("app.db.queries.get_setting", return_value="gemini")
    def test_parses_json_outline(self, _settings, mock_call):
        mock_call.return_value = (json.dumps({"outline": "TOPIC: x"}), {"input_tokens": 10})
        outline, usage = teachback.condense_via_api("long lecture")
        self.assertEqual(outline, "TOPIC: x")
        self.assertEqual(usage["input_tokens"], 10)
        backend, prompt = mock_call.call_args[0]
        self.assertEqual(backend, "gemini")
        self.assertIn("long lecture", prompt)

    @patch("app.analysis.analysis_providers.call_analysis")
    @patch("app.db.queries.get_setting", return_value="claude")
    def test_falls_back_to_raw_text(self, _settings, mock_call):
        mock_call.return_value = ("TOPIC: not json but usable", {})
        outline, _ = teachback.condense_via_api("lecture")
        self.assertEqual(outline, "TOPIC: not json but usable")


if __name__ == "__main__":
    unittest.main()
