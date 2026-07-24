import unittest


def _session(case_id="cardio_001", **scores):
    return {
        "mode": "encounter",
        "case_id": case_id,
        "raw_case_json": {"id": case_id},
        "grammar_score": scores.get("grammar", 8.0),
        "medical_accuracy_score": scores.get("medical_accuracy", 8.0),
        "clinical_reasoning_score": scores.get("clinical_reasoning", 8.0),
        "professionalism_score": scores.get("professionalism", 8.0),
        "fluency_score": scores.get("fluency", 8.0),
    }


class TestLearningRoadmap(unittest.TestCase):
    def test_new_user_starts_with_foundations(self):
        from app.analysis.learning_roadmap import build_us_clinical_english_roadmap

        cards = build_us_clinical_english_roadmap([], due_count=0)
        self.assertEqual(cards[0]["key"], "foundations")
        self.assertEqual(cards[0]["status"], "Start here")

    def test_due_errors_take_priority(self):
        from app.analysis.learning_roadmap import build_us_clinical_english_roadmap

        cards = build_us_clinical_english_roadmap([_session()], due_count=3)
        self.assertEqual(cards[0]["key"], "my_mistakes")
        self.assertIn("review", cards[0]["route"].get("action", ""))

    def test_low_medical_vocabulary_prioritizes_plain_language(self):
        from app.analysis.learning_roadmap import build_us_clinical_english_roadmap

        cards = build_us_clinical_english_roadmap(
            [_session(medical_accuracy=5.8, grammar=8.0, fluency=8.0)],
            due_count=0,
        )
        keys = [c["key"] for c in cards[:2]]
        self.assertIn("plain_language", keys)

    def test_low_structure_prioritizes_register_switching(self):
        from app.analysis.learning_roadmap import build_us_clinical_english_roadmap

        cards = build_us_clinical_english_roadmap(
            [_session(clinical_reasoning=5.9, grammar=8.0, fluency=8.0)],
            due_count=0,
        )
        keys = [c["key"] for c in cards[:3]]
        self.assertIn("register_switching", keys)

    def test_post_session_plan_uses_corrections_and_fluency(self):
        from app.analysis.learning_roadmap import build_post_session_practice_plan

        plan = build_post_session_practice_plan(
            {
                "overall_scores": {"communication_fluency": 6.0},
                "corrections": [{"corrected": "Could you tell me more?"}],
                "fluency_metrics": {"wpm": 75, "filler_density": 12.5},
            },
            {"case_name": "Test Case"},
        )
        titles = " ".join(item["title"] for item in plan)
        self.assertIn("Repair", titles)
        self.assertIn("Shadow", titles)
        self.assertTrue(any(item["cta"] == "Practice corrections" for item in plan))

    def test_post_session_plan_uses_low_structure(self):
        from app.analysis.learning_roadmap import build_post_session_practice_plan

        plan = build_post_session_practice_plan(
            {"overall_scores": {"clinical_reasoning": 6.0}},
            {"case_name": "Test Case"},
        )
        self.assertTrue(any(item["cta"] == "Register switching" for item in plan))


if __name__ == "__main__":
    unittest.main()
