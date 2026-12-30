"""Model pickers and Gemini model normalization — port of Android's ``GeminiAnalysisModelTest.kt``.

The first test is the one Android added on 2026-10-01 (bfbc553f) together with
the new preset lists; the rest pin behaviour the desktop already had, so a
stored model selection keeps working across the preset change.
"""
from __future__ import annotations

from app.analysis import analysis_providers
from app.api import gemini_service, models_fetcher
from app.voice import realtime_protocol


def test_latest_model_pickers_separate_analysis_from_patient_voice_and_specialized_audio():
    models = [
        "gemini-3.8-flash", "gemini-3.8-live", "gemini-3.8-live-extended-thinking",
        "gemini-3.8-flash-tts", "gemini-3.5-transcribe-live", "gemini-3.5-live-translate",
        "gemini-3.1-flash-image", "gemini-omni-1.1-flash", "gemini-2.0-flash-exp",
    ]
    analysis = models_fetcher.filter_analysis_models("gemini", models)
    live = models_fetcher.filter_live_voice_models("gemini", models)
    assert analysis[0] == "gemini-3.8-flash"
    assert live[0] == "gemini-3.8-live"
    assert "gemini-3.8-live-extended-thinking" in live
    assert "gemini-3.1-pro-preview" in analysis
    assert "gemini-3.5-pro" not in analysis
    assert not any(
        "image" in m or "omni" in m or "live" in m or "tts" in m for m in analysis
    )
    assert not any(
        "transcribe" in m or "translate" in m or "tts" in m or m.startswith("gemini-2.0-")
        for m in live
    )


def test_preset_lists_match_android_head():
    assert models_fetcher.GEMINI_ANALYSIS_PRESETS == [
        "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash",
        "gemini-3.1-pro-preview", "gemini-2.5-pro", "gemini-3.1-flash-lite",
        "gemini-3.5-flash-lite", "gemini-2.5-flash-lite",
    ]
    assert models_fetcher.GEMINI_LIVE_PRESETS == [
        "gemini-3.8-live", "gemini-3.8-live-extended-thinking", "gemini-3.1-flash-live-preview",
    ]
    assert models_fetcher.OPENAI_ANALYSIS_PRESETS == ["gpt-5.1", "gpt-5.6-sol", "gpt-5.6-luna"]
    assert models_fetcher.CLAUDE_ANALYSIS_PRESETS == ["claude-sonnet-5", "claude-opus-4-8", "claude-haiku-4-5"]
    assert models_fetcher.OPENAI_LIVE_PRESETS == ["gpt-realtime-2.1", "gpt-4o-realtime-preview"]


def test_the_2_0_family_is_dropped_even_when_the_account_lists_it():
    listed = ["gemini-2.0-flash", "gemini-2.0-flash-live-001", "GEMINI-2.0-PRO", "gemini-2.5-pro"]
    assert "gemini-2.0-flash" not in models_fetcher.filter_analysis_models("gemini", listed)
    assert "GEMINI-2.0-PRO" not in models_fetcher.filter_analysis_models("gemini", listed)
    assert "gemini-2.0-flash-live-001" not in models_fetcher.filter_live_voice_models("gemini", listed)


def test_defaults_and_fallback_chains_survive_the_preset_change():
    # The presets are what the dropdowns offer; defaults and fallback chains are
    # separate lists that Android did not change, and a stored selection that is
    # no longer a preset must still resolve.
    assert gemini_service.DEFAULT_GEMINI_ANALYSIS_MODEL in models_fetcher.GEMINI_ANALYSIS_PRESETS
    assert realtime_protocol.DEFAULT_GEMINI_LIVE_MODEL in models_fetcher.GEMINI_LIVE_PRESETS
    assert realtime_protocol.DEFAULT_OPENAI_REALTIME_MODEL in models_fetcher.OPENAI_LIVE_PRESETS
    assert analysis_providers.ANALYSIS_MODELS["gemini"] in models_fetcher.GEMINI_ANALYSIS_PRESETS
    assert analysis_providers.ANALYSIS_MODELS["openai"] in models_fetcher.OPENAI_ANALYSIS_PRESETS
    assert gemini_service.GEMINI_FREE_TIER_MODEL_CHAIN[0] == gemini_service.DEFAULT_GEMINI_ANALYSIS_MODEL
    assert analysis_providers.GEMINI_ANALYSIS_FALLBACKS == gemini_service.GEMINI_FREE_TIER_MODEL_CHAIN
    # A previously offered preset that was removed is still a usable model id.
    assert gemini_service.normalize_gemini_analysis_model("gemini-3.1-pro") == "gemini-3.1-pro"
    assert gemini_service.normalize_gemini_analysis_model("gemini-3.5-pro") == "gemini-3.5-pro"


def test_retired_25_model_is_upgraded_to_current_default():
    default = gemini_service.DEFAULT_GEMINI_ANALYSIS_MODEL
    assert gemini_service.normalize_gemini_analysis_model("gemini-2.5-flash") == default
    assert gemini_service.normalize_gemini_analysis_model("models/gemini-2.5-flash") == default
    assert gemini_service.normalize_gemini_analysis_model("gemini-2.0-flash") == default


def test_custom_current_model_is_preserved_and_cleaned():
    assert gemini_service.normalize_gemini_analysis_model("  models/gemini-custom  ") == "gemini-custom"


def test_availability_and_quota_errors_allow_fallback():
    assert gemini_service.is_gemini_analysis_fallback_error("HTTP 404: status NOT_FOUND")
    assert gemini_service.is_gemini_analysis_fallback_error(
        "This model is no longer available to new users")
    assert gemini_service.is_gemini_analysis_fallback_error("429 ResourceExhausted: quota exceeded")


def test_authentication_and_network_errors_are_not_hidden_by_fallback():
    assert not gemini_service.is_gemini_analysis_fallback_error("HTTP 401: invalid API key")
    assert not gemini_service.is_gemini_analysis_fallback_error("Connection timed out")
