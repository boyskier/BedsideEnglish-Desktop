"""Tests for the deferred encounter→presentation builder."""
import json
import unittest

from app.analysis import presentation_builder as pb


def _encounter_session(**overrides):
    case = {
        "id": "cardio_001",
        "patient_name": "John Miller",
        "age": 58,
        "gender": "male",
        "chief_complaint": "chest pain for 2 hours",
        "hpi_details": "substernal pressure, started at rest",
        "pmh": "HTN, T2DM",
        "medications": "lisinopril",
        "social_hx": "smoker",
        "reference_soap": {"subjective": "s", "objective": "o", "assessment": "a", "plan": "p"},
    }
    transcript = [
        {"turn_index": 0, "role": "user", "text": "What brings you in today?"},
        {"turn_index": 1, "role": "patient", "text": "My chest hurts."},
    ]
    session = {
        "id": 42,
        "mode": "encounter",
        "case_name": "John Miller",
        "raw_case_json": json.dumps(case),
        "raw_transcript": json.dumps(transcript),
    }
    session.update(overrides)
    return session


class TestIsPresentable(unittest.TestCase):
    def test_standard_encounter_is_presentable(self):
        self.assertTrue(pb.is_presentable(_encounter_session()))

    def test_wrong_mode_rejected(self):
        self.assertFalse(pb.is_presentable(_encounter_session(mode="interview")))

    def test_drill_persona_rejected(self):
        case = {"id": "drill_x", "persona_override": "You are a coach."}
        self.assertFalse(pb.is_presentable(
            _encounter_session(raw_case_json=json.dumps(case))))

    def test_empty_transcript_rejected(self):
        self.assertFalse(pb.is_presentable(
            _encounter_session(raw_transcript=json.dumps([]))))

    def test_malformed_json_rejected(self):
        self.assertFalse(pb.is_presentable(_encounter_session(raw_case_json="not json")))


class TestBuildPresentationCase(unittest.TestCase):
    def test_returns_none_when_ineligible(self):
        self.assertIsNone(pb.build_presentation_case(_encounter_session(mode="lounge")))

    def test_case_fields(self):
        case = pb.build_presentation_case(_encounter_session())
        self.assertEqual(case["id"], "present_cardio_001")
        self.assertEqual(case["eval_template"], "case_presentation")
        self.assertEqual(case["source_session_id"], 42)
        self.assertTrue(case["kickoff_text"])
        self.assertTrue(case["phrase_categories"])

    def test_persona_contains_ground_truth_and_transcript(self):
        case = pb.build_presentation_case(_encounter_session())
        persona = case["persona_override"]
        self.assertIn("chest pain for 2 hours", persona)
        self.assertIn("HTN, T2DM", persona)
        self.assertIn("What brings you in today?", persona)
        self.assertIn("My chest hurts.", persona)

    def test_long_transcript_truncated_keeps_tail(self):
        transcript = [
            {"turn_index": i, "role": "user", "text": f"turn {i} " + "x" * 200}
            for i in range(100)
        ]
        case = pb.build_presentation_case(
            _encounter_session(raw_transcript=json.dumps(transcript)))
        persona = case["persona_override"]
        self.assertIn("turn 99", persona)
        self.assertIn("earlier turns omitted", persona)

    def test_eval_template_loads(self):
        ev = pb.build_presentation_eval()
        self.assertIsNotNone(ev)
        self.assertIn("summary", ev["output_sections"])


if __name__ == "__main__":
    unittest.main()
