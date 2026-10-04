"""Tests for app/analysis/analysis_providers.py and feedback-backend routing."""
import json
import unittest
from unittest.mock import MagicMock, patch

SAMPLE_PROMPT = "Analyse this transcript and return JSON."
VALID_JSON = {"overall_scores": {"grammar": 7.0}, "summary_feedback": "Nice job overall."}


class TestCallAnalysisClaude(unittest.TestCase):
    def test_claude_returns_text_and_usage(self):
        from app.analysis.analysis_providers import call_analysis
        msg = MagicMock()
        msg.content = [MagicMock(text=json.dumps(VALID_JSON))]
        msg.usage = MagicMock(input_tokens=120, output_tokens=60, cache_read_input_tokens=10)
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}):
            with patch("anthropic.Anthropic") as Client:
                Client.return_value.messages.create.return_value = msg
                text, usage = call_analysis("claude", SAMPLE_PROMPT)
        self.assertIn("overall_scores", text)
        self.assertEqual(usage["input_tokens"], 120)
        self.assertEqual(usage["output_tokens"], 60)
        self.assertEqual(usage["cached_tokens"], 10)

    def test_claude_missing_key_raises(self):
        from app.analysis.analysis_providers import call_analysis
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ValueError) as ctx:
                call_analysis("claude", SAMPLE_PROMPT)
        self.assertIn("ANTHROPIC_API_KEY", str(ctx.exception))

    def test_everyday_domain_uses_non_medical_system_prompt(self):
        from app.analysis.analysis_providers import call_analysis
        msg = MagicMock()
        msg.content = [MagicMock(text=json.dumps(VALID_JSON))]
        msg.usage = None
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}):
            with patch("anthropic.Anthropic") as Client:
                Client.return_value.messages.create.return_value = msg
                call_analysis("claude", SAMPLE_PROMPT, domain="everyday")
        system = Client.return_value.messages.create.call_args.kwargs["system"]
        self.assertIn("everyday spoken-English evaluator", system)
        self.assertNotIn("medical education evaluator", system)


class TestCallAnalysisGemini(unittest.TestCase):
    def test_gemini_returns_text_and_usage(self):
        from app.analysis.analysis_providers import call_analysis
        resp = MagicMock()
        resp.text = json.dumps(VALID_JSON)
        resp.candidates = [MagicMock(finish_reason="STOP")]
        resp.usage_metadata = MagicMock(
            prompt_token_count=200, candidates_token_count=90, cached_content_token_count=0
        )
        fake_genai = MagicMock()
        fake_genai.Client.return_value.models.generate_content.return_value = resp
        fake_google = MagicMock()
        fake_google.genai = fake_genai  # `from google import genai`
        modules = {
            "google": fake_google,
            "google.genai": fake_genai,
            "google.genai.types": fake_genai.types,
        }
        with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}):
            with patch.dict("sys.modules", modules):
                text, usage = call_analysis("gemini", SAMPLE_PROMPT)
        self.assertIn("overall_scores", text)
        self.assertEqual(usage["input_tokens"], 200)
        self.assertEqual(usage["output_tokens"], 90)

    def test_gemini_missing_key_raises(self):
        from app.analysis.analysis_providers import call_analysis
        modules = {
            "google": MagicMock(),
            "google.genai": MagicMock(),
            "google.genai.types": MagicMock(),
        }
        with patch.dict("os.environ", {}, clear=True):
            with patch.dict("sys.modules", modules):
                with self.assertRaises(ValueError) as ctx:
                    call_analysis("gemini", SAMPLE_PROMPT)
        self.assertIn("GEMINI_API_KEY", str(ctx.exception))


class TestCallAnalysisOpenAI(unittest.TestCase):
    def test_openai_returns_text_and_usage(self):
        from app.analysis.analysis_providers import call_analysis
        resp = MagicMock()
        resp.choices = [MagicMock(message=MagicMock(content=json.dumps(VALID_JSON)))]
        resp.usage = MagicMock(prompt_tokens=150, completion_tokens=70)
        fake_openai = MagicMock()
        fake_openai.OpenAI.return_value.chat.completions.create.return_value = resp
        with patch.dict("os.environ", {"OPENAI_API_KEY": "k"}):
            with patch.dict("sys.modules", {"openai": fake_openai}):
                text, usage = call_analysis("openai", SAMPLE_PROMPT)
        self.assertIn("overall_scores", text)
        self.assertEqual(usage["input_tokens"], 150)
        self.assertEqual(usage["output_tokens"], 70)
        self.assertEqual(usage["cached_tokens"], 0)
        # GPT-5.x reasoning models reject max_tokens/temperature — verify the
        # call uses the reasoning-model parameter names instead.
        kwargs = fake_openai.OpenAI.return_value.chat.completions.create.call_args.kwargs
        self.assertIn("max_completion_tokens", kwargs)
        self.assertNotIn("max_tokens", kwargs)
        self.assertNotIn("temperature", kwargs)

    def test_openai_missing_key_raises(self):
        from app.analysis.analysis_providers import call_analysis
        with patch.dict("os.environ", {"OPENAI_API_KEY": ""}, clear=True):
            with patch.dict("sys.modules", {"openai": MagicMock()}):
                with self.assertRaises(ValueError) as ctx:
                    call_analysis("openai", SAMPLE_PROMPT)
        self.assertIn("OPENAI_API_KEY", str(ctx.exception))


class TestRunAnalysisRouting(unittest.TestCase):
    """run_analysis() should honour the feedback_backend setting."""

    SAMPLE_TRANSCRIPT = [{"turn_index": 0, "role": "patient", "text": "I have a cough."}]
    SAMPLE_CASE = {"id": "pulm_001", "chief_complaint": "cough"}
    SAMPLE_EVAL = {"output_sections": ["scores", "summary"]}

    def test_routes_to_gemini_when_selected(self):
        from app.analysis.feedback_engine import run_analysis
        with patch("app.analysis.feedback_engine._resolve_feedback_backend", return_value="gemini"):
            with patch("app.analysis.analysis_providers.call_analysis",
                       return_value=(json.dumps(VALID_JSON), {"input_tokens": 1, "output_tokens": 1, "cached_tokens": 0})) as call:
                result = run_analysis(self.SAMPLE_TRANSCRIPT, self.SAMPLE_CASE, self.SAMPLE_EVAL)
        call.assert_called_once()
        self.assertEqual(call.call_args[0][0], "gemini")
        self.assertEqual(result["summary_feedback"], "Nice job overall.")

    def test_everyday_analysis_does_not_mutate_clinical_srs(self):
        from app.analysis.feedback_engine import run_analysis

        case = {"id": "mailroom", "survival_mode": True, "session_mode": "survival"}
        with patch("app.analysis.feedback_engine._resolve_feedback_backend", return_value="gemini"), \
             patch("app.analysis.analysis_providers.call_analysis", return_value=(
                 json.dumps(VALID_JSON),
                 {"input_tokens": 1, "output_tokens": 1, "cached_tokens": 0},
             )), \
             patch("app.analysis.srs_engine.ingest_corrections") as ingest, \
             patch("app.analysis.srs_engine.register_absence") as absence:
            run_analysis(
                self.SAMPLE_TRANSCRIPT, case, self.SAMPLE_EVAL, session_id=999999,
            )

        ingest.assert_not_called()
        absence.assert_not_called()

    def test_invalid_json_raises_value_error_with_backend_name(self):
        from app.analysis.feedback_engine import run_analysis
        with patch("app.analysis.feedback_engine._resolve_feedback_backend", return_value="openai"):
            with patch("app.analysis.analysis_providers.call_analysis",
                       return_value=("not json", {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0})):
                with self.assertRaises(ValueError) as ctx:
                    run_analysis(self.SAMPLE_TRANSCRIPT, self.SAMPLE_CASE, self.SAMPLE_EVAL)
        self.assertIn("openai", str(ctx.exception))

    def test_repairs_model_trailing_commas_without_touching_string_content(self):
        from app.analysis.feedback_engine import run_analysis
        raw = '''```json
        {
          "overall_scores": {"grammar": 7.0,},
          "corrections": [{
            "explanation": "Keep this literal text: ,} and ,]", 
          }],
          "summary_feedback": "Nice job overall.",
        }
        ```'''
        with patch("app.analysis.feedback_engine._resolve_feedback_backend", return_value="gemini"), \
             patch("app.analysis.analysis_providers.call_analysis", return_value=(
                 raw, {"input_tokens": 1, "output_tokens": 1, "cached_tokens": 0},
             )):
            result = run_analysis(self.SAMPLE_TRANSCRIPT, self.SAMPLE_CASE, self.SAMPLE_EVAL)
        self.assertEqual(result["overall_scores"]["grammar"], 7.0)
        self.assertEqual(
            result["corrections"][0]["explanation"],
            "Keep this literal text: ,} and ,]",
        )

    def test_resolve_backend_defaults_to_gemini(self):
        from app.analysis.feedback_engine import _resolve_feedback_backend
        with patch("app.db.queries.get_setting", side_effect=Exception("no db")):
            self.assertEqual(_resolve_feedback_backend(), "gemini")

    def test_resolve_backend_rejects_unknown(self):
        from app.analysis.feedback_engine import _resolve_feedback_backend
        with patch("app.db.queries.get_setting", return_value="llama"):
            self.assertEqual(_resolve_feedback_backend(), "gemini")


class TestComputeAnalysisCost(unittest.TestCase):
    def test_gemini_and_openai_costs_positive(self):
        from app.analysis.cost_tracker import compute_analysis_cost
        self.assertGreater(compute_analysis_cost("gemini", 1_000_000, 1_000_000), 0.0)
        self.assertGreater(compute_analysis_cost("openai", 1_000_000, 1_000_000), 0.0)

    def test_claude_path_matches_compute_claude_cost(self):
        from app.analysis.cost_tracker import compute_analysis_cost, compute_claude_cost
        self.assertEqual(compute_analysis_cost("claude", 5000, 1000), compute_claude_cost(5000, 1000))

    def test_report_uses_provider_label_and_model(self):
        from app.analysis.cost_tracker import build_report_from_session, format_report_text
        session = {"id": 1, "voice_backend": "gemini", "mode": "encounter", "case_name": "x"}
        report = build_report_from_session(
            session, analysis_provider="openai",
            analysis_usage={"input_tokens": 100, "output_tokens": 50, "cached_tokens": 0},
        )
        self.assertEqual(report.analysis_provider, "openai")
        self.assertEqual(report.claude_input_tokens, 100)
        text = format_report_text(report)
        self.assertIn("OpenAI API", text)
        self.assertIn("gpt-5.1", text)


class TestAnalysisProviderEdgeCases(unittest.TestCase):
    def test_claude_api_rate_limit(self):
        from app.analysis.analysis_providers import call_analysis
        import anthropic
        
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}):
            with patch("anthropic.Anthropic") as Client:
                err = anthropic.RateLimitError(
                    message="Rate limit exceeded",
                    response=MagicMock(status_code=429),
                    body={"error": {"message": "Rate limit exceeded"}}
                )
                Client.return_value.messages.create.side_effect = err
                with self.assertRaises(anthropic.RateLimitError):
                    call_analysis("claude", SAMPLE_PROMPT)

    def test_claude_context_limit_exceeded(self):
        from app.analysis.analysis_providers import call_analysis
        import anthropic
        
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}):
            with patch("anthropic.Anthropic") as Client:
                err = anthropic.BadRequestError(
                    message="Prompt exceeds max length",
                    response=MagicMock(status_code=400),
                    body={"error": {"message": "Prompt exceeds max length"}}
                )
                Client.return_value.messages.create.side_effect = err
                with self.assertRaises(anthropic.BadRequestError):
                    call_analysis("claude", SAMPLE_PROMPT)

    def test_gemini_fallback_on_rate_limit(self):
        from app.analysis.analysis_providers import call_analysis
        fake_genai = MagicMock()
        fake_google = MagicMock()
        fake_google.genai = fake_genai
        modules = {
            "google": fake_google,
            "google.genai": fake_genai,
            "google.genai.types": fake_genai.types,
        }

        # Keyed off the chain rather than off model names: which model sits in
        # which slot is a tuning decision that has already moved once, and a test
        # that pins the names fails on the next reshuffle without a bug existing.
        from app.analysis.analysis_providers import GEMINI_ANALYSIS_FALLBACKS
        first, second = GEMINI_ANALYSIS_FALLBACKS[0], GEMINI_ANALYSIS_FALLBACKS[1]

        def side_effect(model, contents, config=None):
            if model == first:
                raise Exception("ResourceExhausted: 429 rate limit exceeded")
            elif model == second:
                resp = MagicMock()
                resp.text = json.dumps(VALID_JSON)
                resp.candidates = [MagicMock(finish_reason="STOP")]
                resp.usage_metadata = MagicMock(
                    prompt_token_count=100, candidates_token_count=50, cached_content_token_count=0
                )
                return resp
            raise Exception("Model not mocked")

        fake_genai.Client.return_value.models.generate_content.side_effect = side_effect

        with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}):
            with patch.dict("sys.modules", modules):
                text, usage = call_analysis("gemini", SAMPLE_PROMPT)

        self.assertIn("overall_scores", text)
        self.assertEqual(usage["model_used"], second)
        self.assertEqual(usage["input_tokens"], 100)

    def test_gemini_retries_then_falls_back_on_truncated_json(self):
        """gemini-3.5-flash intermittently stops mid-JSON with finish=STOP
        (seen live). The call must retry the model once, then move on to the
        next fallback model instead of handing broken JSON to the parser."""
        from app.analysis.analysis_providers import call_analysis
        fake_genai = MagicMock()
        fake_google = MagicMock()
        fake_google.genai = fake_genai
        modules = {
            "google": fake_google,
            "google.genai": fake_genai,
            "google.genai.types": fake_genai.types,
        }

        def make_resp(text):
            resp = MagicMock()
            resp.text = text
            resp.candidates = [MagicMock(finish_reason="STOP")]
            resp.usage_metadata = MagicMock(
                prompt_token_count=100, candidates_token_count=50,
                cached_content_token_count=0,
            )
            return resp

        from app.analysis.analysis_providers import GEMINI_ANALYSIS_FALLBACKS
        first, second = GEMINI_ANALYSIS_FALLBACKS[0], GEMINI_ANALYSIS_FALLBACKS[1]

        def side_effect(model, contents, config=None):
            if model == first:
                return make_resp('{"overall_scores": {"grammar": 7.0}, "corrections": [{"original": "cut of')
            return make_resp(json.dumps(VALID_JSON))

        fake_genai.Client.return_value.models.generate_content.side_effect = side_effect

        with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}):
            with patch.dict("sys.modules", modules):
                text, usage = call_analysis("gemini", SAMPLE_PROMPT)

        json.loads(text)  # complete JSON from the fallback model
        self.assertEqual(usage["model_used"], second)
        # Two attempts on the broken model, one on the working fallback.
        self.assertEqual(
            fake_genai.Client.return_value.models.generate_content.call_count, 3
        )

    def test_gemini_returns_longest_broken_response_when_all_models_truncate(self):
        """If every model truncates, the longest attempt is returned so the
        caller's salvage parser can keep the complete leading sections."""
        from app.analysis.analysis_providers import call_analysis
        fake_genai = MagicMock()
        fake_google = MagicMock()
        fake_google.genai = fake_genai
        modules = {
            "google": fake_google,
            "google.genai": fake_genai,
            "google.genai.types": fake_genai.types,
        }
        broken = '{"overall_scores": {"grammar": 7.0}, "corrections": [{"original": "cut of'
        resp = MagicMock()
        resp.text = broken
        resp.candidates = [MagicMock(finish_reason="STOP")]
        resp.usage_metadata = None
        fake_genai.Client.return_value.models.generate_content.return_value = resp

        with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}):
            with patch.dict("sys.modules", modules):
                text, usage = call_analysis("gemini", SAMPLE_PROMPT)

        self.assertEqual(text, broken)

    def test_gemini_all_fallbacks_fail(self):
        from app.analysis.analysis_providers import call_analysis
        fake_genai = MagicMock()
        fake_google = MagicMock()
        fake_google.genai = fake_genai
        modules = {
            "google": fake_google,
            "google.genai": fake_genai,
            "google.genai.types": fake_genai.types,
        }

        # Raise 429 for all models
        fake_genai.Client.return_value.models.generate_content.side_effect = Exception("429 rate limit exceeded")

        from app.api.errors import ApiRequestException, QUOTA

        with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}):
            with patch.dict("sys.modules", modules):
                with self.assertRaises(ApiRequestException) as ctx:
                    call_analysis("gemini", SAMPLE_PROMPT)

        # An exhausted chain reports itself as such so an outer retry layer does
        # not re-run a call that already tried every model twice (ledger LOG-31).
        self.assertEqual(QUOTA, ctx.exception.kind)
        self.assertTrue(ctx.exception.exhausted_fallback_chain)
        # The provider's own error text must never reach a user-facing message.
        self.assertNotIn("rate limit exceeded", str(ctx.exception))

    def test_gemini_fails_on_non_rate_limit(self):
        from app.analysis.analysis_providers import call_analysis
        fake_genai = MagicMock()
        fake_google = MagicMock()
        fake_google.genai = fake_genai
        modules = {
            "google": fake_google,
            "google.genai": fake_genai,
            "google.genai.types": fake_genai.types,
        }

        # Raise non-429 error
        fake_genai.Client.return_value.models.generate_content.side_effect = Exception("400 Bad Request: invalid request")

        with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}):
            with patch.dict("sys.modules", modules):
                with self.assertRaises(Exception) as ctx:
                    call_analysis("gemini", SAMPLE_PROMPT)

        # Confirm we did not retry (which would raise ValueError for exhausting the list), 
        # but instead let the non-429 Exception propagate directly.
        self.assertNotIn("All Gemini fallback models failed", str(ctx.exception))
        self.assertIn("400 Bad Request", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
