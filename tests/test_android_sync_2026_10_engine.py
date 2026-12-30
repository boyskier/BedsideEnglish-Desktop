"""Small engine-level ports from the 2026-09-01 → 2026-10-05 Android sync.

One file for the hunks too small to deserve their own: each test names the
Android file and commit it pins.

* ``api/GeminiService.kt`` — ``generateContentWithAudioParts(longForm)``
* ``api/ClaudeService.kt`` — caller-adjustable ``max_tokens``
* ``analysis/AnalysisEngine.kt`` — ``evaluatePromptsWithUsage``
* ``voice/OpenAIRealtimeClient.kt`` — transcription language hint
* ``analysis/OpenBookEngine.kt`` — ``displayedLevel`` (2c391462)
* ``analysis/PromptBuilder.kt`` — standard-patient brevity rules (2c87d6d2)
"""
from __future__ import annotations

import base64
import json

import pytest

from app.analysis import analysis_providers, open_book_engine, prompt_builder
from app.analysis.open_book_engine import ClosingLevel, OpenBookLevel, OpenBookMicPolicy
from app.api import claude_service, gemini_service, transport
from app.voice.openai_client import OpenAIRealtimeClient


# ── Gemini long-form audio ──────────────────────────────────────────────────

@pytest.fixture
def gemini_requests(monkeypatch):
    calls: list[dict] = []

    def fake_request_text(url, *, provider, method="POST", headers=None, body=None, timeout=None):
        calls.append({"url": url, "payload": json.loads(body.decode("utf-8")), "timeout": timeout})
        return json.dumps({"candidates": [{"content": {"parts": [{"text": '{"turns": []}'}]}}]})

    monkeypatch.setattr(transport, "request_text", fake_request_text)
    return calls


def test_a_clip_keeps_the_short_timeout_and_output_cap(gemini_requests):
    gemini_service.generate_content_with_audio_parts(
        "key", "gemini-3.5-flash",
        [gemini_service.InlineAudioPart(b"RIFFxxxxWAVE", "audio/wav")], "judge this",
    )
    call = gemini_requests[0]
    assert call["timeout"] == gemini_service.AUDIO_READ_TIMEOUT_S == 120.0
    assert call["payload"]["generationConfig"]["maxOutputTokens"] == 4096


def test_long_form_raises_both_and_ignores_the_callers_deadline(gemini_requests):
    gemini_service.generate_content_with_audio_parts(
        "key", "gemini-3.5-flash",
        [gemini_service.InlineAudioPart(b"RIFFxxxxWAVE", "audio/wav")], "transcribe",
        read_timeout_s=10.0, long_form=True,
    )
    call = gemini_requests[0]
    assert call["timeout"] == gemini_service.LONG_FORM_AUDIO_READ_TIMEOUT_S == 300.0
    assert call["payload"]["generationConfig"]["maxOutputTokens"] == 16_384


def test_transcribe_long_recording_sends_one_unlabelled_part_with_the_schema(gemini_requests):
    schema = {"type": "OBJECT", "properties": {"turns": {"type": "ARRAY"}}}
    audio = b"\x00\x01fake-m4a-bytes"
    text = gemini_service.transcribe_long_recording(
        "key", "models/gemini-3.6-flash", audio, "audio/mp4", "Transcribe with speakers.", schema
    )
    assert text == '{"turns": []}'
    call = gemini_requests[0]
    assert call["url"].endswith("/models/gemini-3.6-flash:generateContent")
    assert call["timeout"] == 300.0
    config = call["payload"]["generationConfig"]
    assert config == {
        "responseMimeType": "application/json",
        "maxOutputTokens": 16_384,
        "temperature": 0.1,
        "responseSchema": schema,
    }
    parts = call["payload"]["contents"][0]["parts"]
    assert parts == [
        {"text": "Transcribe with speakers."},
        {"inlineData": {"mimeType": "audio/mp4",
                        "data": base64.b64encode(audio).decode("ascii")}},
    ]


def test_transcribe_long_recording_refuses_a_blank_key():
    with pytest.raises(ValueError, match="Gemini API key is empty"):
        gemini_service.transcribe_long_recording("  ", "m", b"x", "audio/wav", "p")


# ── Claude output cap ───────────────────────────────────────────────────────

def test_claude_payload_keeps_the_default_cap_and_accepts_a_larger_one():
    assert claude_service.DEFAULT_MAX_TOKENS == claude_service.MAX_TOKENS == 4096
    assert claude_service.build_payload("m", "p", None)["max_tokens"] == 4096
    assert claude_service.build_payload("m", "p", "s", temperature=0.1, max_tokens=8192)["max_tokens"] == 8192


def test_claude_usage_call_forwards_the_cap(monkeypatch):
    sent: list[dict] = []

    def fake_request_text(url, *, provider, method="POST", headers=None, body=None, timeout=None):
        sent.append(json.loads(body.decode("utf-8")))
        return json.dumps({"content": [{"type": "text", "text": "{}"}],
                           "usage": {"input_tokens": 1, "output_tokens": 2}})

    monkeypatch.setattr(transport, "request_text", fake_request_text)
    claude_service.generate_content_with_usage("key", "claude-sonnet-5", "p", "s", max_tokens=8192)
    claude_service.generate_content_with_usage("key", "claude-sonnet-5", "p", "s")
    assert [payload["max_tokens"] for payload in sent] == [8192, 4096]


# ── Caller-built analysis prompts ───────────────────────────────────────────

def test_evaluate_prompts_with_usage_routes_both_prompts_to_the_backend(monkeypatch):
    seen: dict = {}

    def fake_gemini(prompt, system_prompt=""):
        seen["gemini"] = (prompt, system_prompt)
        return "{}", {"model_used": "g"}

    def fake_openai(prompt, system_prompt=""):
        seen["openai"] = (prompt, system_prompt)
        return "{}", {"model_used": "o"}

    def fake_claude(prompt, system_prompt="", max_tokens=analysis_providers.CLAUDE_MAX_TOKENS):
        seen["claude"] = (prompt, system_prompt, max_tokens)
        return "{}", {"model_used": "c"}

    monkeypatch.setattr(analysis_providers, "_call_gemini", fake_gemini)
    monkeypatch.setattr(analysis_providers, "_call_openai", fake_openai)
    monkeypatch.setattr(analysis_providers, "_call_claude", fake_claude)

    for backend in ("gemini", "openai", "claude"):
        raw, usage = analysis_providers.evaluate_prompts_with_usage(backend, "SYSTEM", "USER")
        assert raw == "{}" and usage["model_used"] == backend[0]
    assert seen["gemini"] == ("USER", "SYSTEM")
    assert seen["openai"] == ("USER", "SYSTEM")
    # Only Claude takes the larger output cap, as on Android.
    assert seen["claude"] == ("USER", "SYSTEM", 8192)

    analysis_providers.evaluate_prompts_with_usage("claude", "S", "U", max_output_tokens=12_000)
    assert seen["claude"] == ("U", "S", 12_000)


def test_the_ordinary_analysis_call_still_uses_claudes_default_cap(monkeypatch):
    seen: list = []

    def fake_claude(prompt, system_prompt=""):  # the pre-existing two-argument shape
        seen.append((prompt, system_prompt))
        return "{}", {}

    monkeypatch.setattr(analysis_providers, "_call_claude", fake_claude)
    analysis_providers.call_analysis("claude", "PROMPT")
    assert seen == [("PROMPT", analysis_providers.analysis_system_prompt("clinical"))]


# ── OpenAI Realtime transcription language ──────────────────────────────────

def test_english_sessions_send_no_transcription_language():
    config = OpenAIRealtimeClient.build_session_config("prompt", {}, "gpt-realtime-2.1")
    assert config["audio"]["input"]["transcription"] == {"model": "gpt-4o-mini-transcribe"}
    blank = OpenAIRealtimeClient.build_session_config(
        "prompt", {"transcription_language": "  "}, "gpt-realtime-2.1")
    assert blank["audio"]["input"]["transcription"] == {"model": "gpt-4o-mini-transcribe"}


def test_a_transcription_language_hint_is_passed_through():
    config = OpenAIRealtimeClient.build_session_config(
        "prompt", {"transcription_language": "ko"}, "gpt-realtime-2.1")
    assert config["audio"]["input"]["transcription"] == {
        "model": "gpt-4o-mini-transcribe", "language": "ko",
    }


# ── Open Book displayed level ───────────────────────────────────────────────

def test_a_briefed_session_reads_at_least_at_checklist_level():
    for level in (OpenBookLevel.HIDDEN, OpenBookLevel.SHORTLIST, OpenBookLevel.DIAGNOSIS):
        assert open_book_engine.displayed_level(level, briefed=True) is OpenBookLevel.CHECKLIST
        assert open_book_engine.displayed_level(level, briefed=False) is level
    for level in (OpenBookLevel.CHECKLIST, OpenBookLevel.SCRIPT):
        assert open_book_engine.displayed_level(level, briefed=True) is level


def test_a_briefed_learner_is_not_muted_while_reading_aloud():
    # The mic hold is judged on the displayed level: unbriefed at HIDDEN the
    # sheet holds the mic, briefed it must not.
    policy = next(p for p in OpenBookMicPolicy
                  if p not in (OpenBookMicPolicy.NEVER, OpenBookMicPolicy.ALWAYS))
    hidden = OpenBookLevel.HIDDEN
    assert open_book_engine.should_hold_mic(policy, hidden, ClosingLevel.HIDDEN) is True
    shown = open_book_engine.displayed_level(hidden, briefed=True)
    assert open_book_engine.should_hold_mic(policy, shown, ClosingLevel.HIDDEN) is False


# ── Standard patient answers only what was asked ────────────────────────────

def test_the_standard_patient_carries_the_brevity_rules_before_the_closure_addendum():
    prompt = prompt_builder.build_patient_prompt({"patient_name": "Mr. Lee"})
    assert 'MOST IMPORTANT — answer only what the doctor just asked' in prompt
    assert prompt.index('MOST IMPORTANT') < prompt.index('ENDING THE VISIT NATURALLY')
    assert "WHO LEADS THE VISIT" in prompt
    assert "Never steer the visit, finish the doctor's sentence, or wrap the visit up yourself" in prompt
    assert "answer fully and naturally" not in prompt


def test_free_form_drill_personas_do_not_get_the_patient_brevity_rules():
    prompt = prompt_builder.build_patient_prompt({"persona_override": "You are a senior registrar."})
    assert "HOW MUCH TO SAY" not in prompt


def test_the_follow_up_patient_answers_in_one_short_sentence():
    prompt = prompt_builder.build_follow_up_patient_prompt({"patient_name": "Ms. Kim"})
    assert "Answer only the specific question asked, usually in one short spoken sentence." in prompt
    assert "give only the main interval change, then wait for follow-up questions." in prompt
    assert "1-3 natural spoken sentences" not in prompt
