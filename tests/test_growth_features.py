import json
import unittest
from datetime import date


class TestDailyMission(unittest.TestCase):
    def test_new_user_gets_warmup(self):
        from app.analysis.daily_mission import build_daily_mission

        mission = build_daily_mission([], due_count=0, today=date(2026, 6, 24))
        # New users get a friendly no-pressure warm-up first, not a diagnostic.
        self.assertEqual(mission["priority"], "warmup")
        self.assertEqual(mission["route"]["tab"], "encounter")
        self.assertEqual(mission["route"]["system"], "foundations")
        self.assertEqual(mission["route"]["case_id"], "warmup_chat")

    def test_due_errors_take_priority(self):
        from app.analysis.daily_mission import build_daily_mission

        mission = build_daily_mission([{"grammar_score": 8.0}], due_count=2)
        self.assertEqual(mission["priority"], "srs_review")
        self.assertEqual(mission["route"]["action"], "review")

    def test_weak_metric_routes_to_drill(self):
        from app.analysis.daily_mission import build_daily_mission

        mission = build_daily_mission(
            [{"medical_accuracy_score": 5.5, "grammar_score": 8.0, "fluency_score": 8.0}],
            due_count=0,
        )
        self.assertEqual(mission["weakest_metric"], "medical_accuracy")
        self.assertEqual(mission["route"]["case_id"], "drill_plain_language")

    def test_build_daily_mission_handles_none_session_item(self):
        # None values are filtered out; an all-None list behaves like empty → warmup
        from app.analysis.daily_mission import build_daily_mission
        mission = build_daily_mission([None], due_count=0)  # type: ignore[list-item]
        self.assertEqual(mission["priority"], "warmup")


class TestDemoMode(unittest.TestCase):
    def test_factory_returns_mock_for_demo_backend(self):
        import queue
        from unittest.mock import patch
        from app.voice.factory import create_voice_client
        from app.voice.mock_client import MockVoiceClient

        with patch("app.voice.factory.get_setting", return_value="demo"):
            client = create_voice_client(queue.Queue(), dev_mode=False, mode="encounter")
        self.assertIsInstance(client, MockVoiceClient)

    def test_run_analysis_demo_uses_mock(self):
        from unittest.mock import patch
        from app.analysis.feedback_engine import run_analysis

        with patch("app.analysis.feedback_engine._resolve_feedback_backend", return_value="demo"):
            result = run_analysis(
                [{"role": "user", "turn_index": 1, "text": "Could you tell me more?"}],
                {"id": "demo_case"},
                {"output_sections": ["scores", "summary"]},
            )
        self.assertIn("overall_scores", result)
        self.assertIn("summary_feedback", result)


class TestDiagnosticProfile(unittest.TestCase):
    def test_no_profile(self):
        from app.analysis.diagnostic import build_diagnostic_profile

        profile = build_diagnostic_profile([])
        self.assertFalse(profile["has_profile"])

    def test_profile_uses_scores(self):
        from app.analysis.diagnostic import build_diagnostic_profile

        profile = build_diagnostic_profile([
            {
                "case_id": "diagnostic_english_baseline",
                "created_at": "2026-06-24T00:00:00",
                "grammar_score": 8.0,
                "medical_accuracy_score": 7.0,
                "clinical_reasoning_score": 6.0,
                "professionalism_score": 8.0,
                "fluency_score": 7.0,
            }
        ])
        self.assertTrue(profile["has_profile"])
        self.assertIn("structure", profile["averages"])
        self.assertTrue(profile["priorities"])


class TestMistakeGenome(unittest.TestCase):
    def test_empty_genome(self):
        from app.analysis.mistake_genome import build_mistake_genome

        genome = build_mistake_genome([])
        self.assertEqual(genome["total_items"], 0)
        self.assertIn("No mistake", genome["headline"])

    def test_dominant_category(self):
        from app.analysis.mistake_genome import build_mistake_genome

        genome = build_mistake_genome([
            {"category": "articles", "seen_count": 4, "lapses": 1, "state": "learning"},
            {"category": "register", "seen_count": 1, "lapses": 0, "state": "mastered"},
        ])
        self.assertEqual(genome["top_categories"][0]["category"], "articles")
        self.assertEqual(genome["active_items"], 1)


class TestGuidedPath(unittest.TestCase):
    def test_guided_path_marks_first_unfinished_next(self):
        from app.analysis.guided_path import build_guided_path

        path = build_guided_path([])
        self.assertEqual(path["completed"], 0)
        self.assertEqual(path["steps"][0]["status"], "Next")

    def test_guided_path_marks_completed_case_ids(self):
        from app.analysis.guided_path import build_guided_path

        path = build_guided_path([{"case_id": "drill_plain_language"}])
        plain = [s for s in path["steps"] if s["key"] == "plain_language"][0]
        self.assertTrue(plain["completed"])


class TestIntelligibility(unittest.TestCase):
    def test_intelligibility_flags_long_jargon_turn(self):
        from app.analysis.intelligibility import compute_intelligibility_metrics

        transcript = [{
            "role": "user",
            "text": (
                "Hypertension and myocardial infarction are important because hypertension "
                "can cause tachycardia and contraindication issues and I will now continue "
                "with a very long explanation without checking understanding or using clear "
                "signposting for this patient who may not understand medical jargon at all."
            ),
        }]
        result = compute_intelligibility_metrics(transcript)
        self.assertGreater(result["jargon_density"], 2.0)
        self.assertTrue(result["coaching"])


class TestScoringCalibration(unittest.TestCase):
    def test_low_confidence_for_short_transcript(self):
        from app.analysis.scoring_calibration import build_score_reliability

        reliability = build_score_reliability(
            {"overall_scores": {"grammar": 8.0}, "checklist_results": []},
            [{"role": "user", "text": "Yes."}],
            {},
            {"exam_mode": True},
        )
        self.assertEqual(reliability["confidence"], "low")
        self.assertIn("practice_estimate_not_official", reliability["flags"])

    def test_high_confidence_with_words_and_evidence(self):
        from app.analysis.scoring_calibration import build_score_reliability

        transcript = [{"role": "user", "text": "word " * 220}]
        checklist = [
            {"required": True, "passed": True, "evidence": "direct quote"},
            {"required": True, "passed": False, "evidence": None},
        ]
        reliability = build_score_reliability(
            {"overall_scores": {"grammar": 8.0, "professionalism": 8.5}, "checklist_results": checklist},
            transcript,
        )
        self.assertEqual(reliability["confidence"], "high")

    def test_scoring_calibration_handles_none_analysis(self):
        # Passing None analysis should be handled gracefully by scoring_calibration (fails with AttributeError in current code)
        from app.analysis.scoring_calibration import build_score_reliability
        reliability = build_score_reliability(None, [{"role": "user", "text": "hello"}])  # type: ignore[arg-type]
        self.assertEqual(reliability["confidence"], "low")

    def test_scoring_calibration_handles_none_transcript(self):
        # Passing None transcript should be handled gracefully by scoring_calibration (fails with TypeError in current code)
        from app.analysis.scoring_calibration import build_score_reliability
        reliability = build_score_reliability({"overall_scores": {}}, None)  # type: ignore[arg-type]
        self.assertEqual(reliability["confidence"], "low")


class TestShareReport(unittest.TestCase):
    def test_share_card_is_deidentified(self):
        from app.export.share_report import build_share_card

        card = build_share_card({
            "created_at": "2026-06-24T00:00:00",
            "mode": "exam",
            "case_name": "Mr. Identifiable Patient",
            "raw_claude_response": json.dumps({
                "overall_scores": {"grammar": 8.0},
                "fluency_metrics": {"wpm": 110, "filler_density": 3.0},
                "intelligibility": {"grade": "Comfortably intelligible", "score": 8.5},
                "corrections": [{"corrected": "Could you tell me more?"}],
                "summary_feedback": "Good progress.",
            }),
        })
        self.assertIn("MedVoiceTrainer Practice Card", card)
        self.assertNotIn("Mr. Identifiable Patient", card)

    def test_everyday_share_card_uses_nonclinical_privacy_copy(self):
        from app.export.share_report import build_share_card

        card = build_share_card({"mode": "survival"})
        self.assertIn("personal conversation", card)
        self.assertNotIn("patient-identifying", card)


class TestProgressReport(unittest.TestCase):
    def test_progress_report_empty(self):
        from app.analysis.progress_report import build_progress_report

        report = build_progress_report([])
        self.assertFalse(report["has_data"])

    def test_progress_report_formats_bullets(self):
        from app.analysis.progress_report import build_progress_report, format_progress_report

        sessions = [
            {
                "created_at": "2026-01-01T00:00:00",
                "raw_claude_response": json.dumps({"fluency_metrics": {"filler_density": 10, "wpm": 80}}),
                "grammar_score": 6.0,
                "medical_accuracy_score": 6.0,
                "clinical_reasoning_score": 6.0,
                "professionalism_score": 6.0,
                "fluency_score": 6.0,
            },
            {
                "created_at": "2026-02-01T00:00:00",
                "raw_claude_response": json.dumps({"fluency_metrics": {"filler_density": 5, "wpm": 105}}),
                "grammar_score": 8.0,
                "medical_accuracy_score": 8.0,
                "clinical_reasoning_score": 8.0,
                "professionalism_score": 8.0,
                "fluency_score": 8.0,
            },
        ]
        report = build_progress_report(sessions, {"mastered": 2, "active": 1})
        text = format_progress_report(report)
        self.assertTrue(report["has_data"])
        self.assertIn("Progress Report", text)


class TestExamMode(unittest.TestCase):
    def test_osce_scenario_builds_patient_prompt(self):
        from app.analysis.exam_mode import build_exam_prompt, list_exam_scenarios

        scenario = [s for s in list_exam_scenarios("osce") if s["id"] == "osce_history_chest_pain"][0]
        prompt = build_exam_prompt(scenario)
        self.assertIn("Chief complaint", prompt)
        self.assertIn("EXAM PRACTICE RULES", prompt)


if __name__ == "__main__":
    unittest.main()
