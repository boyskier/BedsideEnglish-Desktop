"""LOG-04 — the pronunciation lab's orchestration, which the vectors cannot reach.

The pure parts (prompts, schemas, both parsers, the Azure evidence gate, the
ranker, the acoustic-metrics block) are pinned to Kotlin by
`tests/golden/vectors/pronunciation_lab_*.golden.json`.

What is left is the part that makes provider calls, and it carries the decisions
that cost the learner most if they drift:

* the blind pass runs **first**, and the reference-aware diagnostic pass is
  skipped entirely when it produced nothing — otherwise expected-text priming
  recreates the false-confidence path the whole design exists to remove;
* Azure's expensive pronunciation-assessment call runs **only** for turns the
  blind transcription already found hard;
* a spent time budget stops the *next* round-trip and keeps everything already
  measured, rather than discarding a session's worth of completed batches.

Provider calls are stubbed. These are read directly off
`analysis/PronunciationEngine.kt`; each test names the rule it holds.
"""
from __future__ import annotations

import json

import pytest

from app.analysis import pronunciation_lab as lab


# ── helpers ──────────────────────────────────────────────────────────────────
def source(turn_index: int, text: str, byte_size: int = 8_000) -> lab.PronunciationAudioSource:
    return lab.PronunciationAudioSource(
        turn_index=turn_index,
        transcript_text=text,
        byte_size=byte_size,
        load_audio=lambda: bytes(byte_size),
    )


def blind_json(turn_index: int, heard: str, comprehensibility: int = 3,
               confidence: float = 0.8, uncertain: list[str] | None = None) -> str:
    return json.dumps([{
        "turn_index": turn_index,
        "heard_transcript": heard,
        "uncertain_words": uncertain or [],
        "comprehensibility": comprehensibility,
        "critical_items_clear": False,
        "confidence": confidence,
    }])


def finding_json(turn_index: int, target: str, severity: str = "moderate",
                 confidence: float = 0.9) -> str:
    return json.dumps([{
        "turn_index": turn_index,
        "target": target,
        "heard_as": "something else",
        "issue": "The word was hard to catch.",
        "coaching_tip": "Slow down on that syllable.",
        "severity": severity,
        "confidence": confidence,
        "pattern": "word_stress",
        "start_ms": 100,
        "end_ms": 900,
    }])


class FakeClock:
    """A clock the test advances by hand, so budget tests are not timing-dependent."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance_ms(self, milliseconds: float) -> None:
        self.now += milliseconds / 1000.0


TRANSCRIPT = "I take metoprolol twenty five milligrams daily."


# ── the time budget ──────────────────────────────────────────────────────────
def test_no_budget_never_runs_out():
    budget = lab.PronunciationTimeBudget(None)
    assert budget.remaining_ms() == float("inf")
    assert not budget.spent()


def test_budget_counts_down_and_reports_spent():
    clock = FakeClock()
    budget = lab.PronunciationTimeBudget(30_000, clock=clock)
    assert budget.remaining_ms() == pytest.approx(30_000)
    clock.advance_ms(20_000)
    assert budget.remaining_ms() == pytest.approx(10_000)
    assert not budget.spent()
    # Below the minimum worthwhile round-trip, not below zero.
    clock.advance_ms(25_100)
    assert budget.spent()


def test_budget_spent_threshold_is_the_minimum_call_budget():
    clock = FakeClock()
    budget = lab.PronunciationTimeBudget(10_000, clock=clock)
    clock.advance_ms(10_000 - lab.MIN_PRONUNCIATION_CALL_BUDGET_MS)
    assert not budget.spent()
    clock.advance_ms(1)
    assert budget.spent()


# ── the Gemini engine ────────────────────────────────────────────────────────
@pytest.fixture
def gemini_calls(monkeypatch):
    """Capture each audio call and reply from a scripted queue."""
    calls: list[dict] = []
    replies: list = []

    def fake(api_key, model, audio_parts, prompt, response_schema=None, read_timeout_s=None):
        calls.append({
            "model": model, "prompt": prompt, "parts": len(audio_parts),
            "read_timeout_s": read_timeout_s,
        })
        if not replies:
            raise AssertionError("unexpected extra provider call")
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(lab.gemini_service, "generate_content_with_audio_parts", fake)
    return calls, replies


def test_gemini_engine_refuses_without_a_key(gemini_calls):
    calls, _ = gemini_calls
    result = lab.analyze_pronunciation_segments_detailed("  ", [source(1, TRANSCRIPT)])
    assert result == lab.PronunciationAnalysisResult()
    assert calls == []


def test_gemini_engine_runs_blind_then_diagnostic(gemini_calls):
    calls, replies = gemini_calls
    replies.extend([
        blind_json(1, "I take meta pro lol twenty five milligrams daily", uncertain=["metoprolol"]),
        finding_json(1, "metoprolol"),
    ])
    result = lab.analyze_pronunciation_segments_detailed("key", [source(1, TRANSCRIPT)])

    assert len(calls) == 2
    # The blind prompt must not contain the intended words.
    assert TRANSCRIPT not in calls[0]["prompt"]
    assert "first-time listener" in calls[0]["prompt"]
    # The diagnostic prompt is the one that gets the expected text.
    assert TRANSCRIPT in calls[1]["prompt"]
    assert [c.corrected for c in result.corrections] == ["metoprolol"]
    assert [o.turn_index for o in result.blind_observations] == [1]


def test_gemini_engine_skips_the_diagnostic_pass_when_blind_found_nothing(gemini_calls):
    """A reference-aware judge must never run without blind evidence."""
    calls, replies = gemini_calls
    replies.append("[]")
    result = lab.analyze_pronunciation_segments_detailed("key", [source(1, TRANSCRIPT)])

    assert len(calls) == 1
    assert result.corrections == []
    assert result.blind_observations == []


def test_gemini_engine_skips_the_batch_when_the_blind_call_fails(gemini_calls):
    calls, replies = gemini_calls
    replies.append(RuntimeError("provider exploded"))
    result = lab.analyze_pronunciation_segments_detailed("key", [source(1, TRANSCRIPT)])

    assert len(calls) == 1
    assert result.blind_observations == []


def test_gemini_engine_keeps_blind_evidence_when_the_budget_runs_out_after_it(gemini_calls, monkeypatch):
    """The round-trip is already paid for; discarding it would waste the learner's wait."""
    calls, replies = gemini_calls
    clock = FakeClock()
    budget = lab.PronunciationTimeBudget(30_000, clock=clock)

    def fake(api_key, model, audio_parts, prompt, response_schema=None, read_timeout_s=None):
        calls.append({"prompt": prompt})
        clock.advance_ms(28_000)  # blind call eats almost the whole budget
        return blind_json(1, "I take something daily", uncertain=["metoprolol"])

    monkeypatch.setattr(lab.gemini_service, "generate_content_with_audio_parts", fake)
    result = lab.analyze_pronunciation_segments_detailed(
        "key", [source(1, TRANSCRIPT)], _budget=budget
    )

    assert len(calls) == 1                      # diagnostic pass never started
    assert len(result.blind_observations) == 1  # but the evidence survived
    assert result.corrections == []


def test_gemini_engine_stops_before_a_batch_it_cannot_finish(monkeypatch):
    clock = FakeClock()
    budget = lab.PronunciationTimeBudget(10_000, clock=clock)
    calls: list[str] = []

    def fake(api_key, model, audio_parts, prompt, response_schema=None, read_timeout_s=None):
        calls.append(prompt)
        clock.advance_ms(6_000)
        return blind_json(audio_parts[0].label.count("x") or 1, "heard words here")

    monkeypatch.setattr(lab.gemini_service, "generate_content_with_audio_parts", fake)
    sources = [source(i, TRANSCRIPT, byte_size=6_000) for i in range(1, 5)]
    lab.analyze_pronunciation_segments_detailed(
        "key", sources, _budget=budget, budget_ms=10_000
    )
    # One batch per source at this size; the budget stops the run early rather
    # than working through all four.
    assert len(calls) < len(sources)


def test_gemini_engine_passes_the_remaining_budget_as_the_socket_timeout(gemini_calls):
    calls, replies = gemini_calls
    replies.extend([blind_json(1, "heard something"), "[]"])
    lab.analyze_pronunciation_segments_detailed(
        "key", [source(1, TRANSCRIPT)], budget_ms=20_000
    )
    assert calls[0]["read_timeout_s"] is not None
    assert 0 < calls[0]["read_timeout_s"] <= 20.0


def test_gemini_engine_passes_no_timeout_when_there_is_no_budget(gemini_calls):
    calls, replies = gemini_calls
    replies.extend([blind_json(1, "heard something"), "[]"])
    lab.analyze_pronunciation_segments_detailed("key", [source(1, TRANSCRIPT)])
    assert calls[0]["read_timeout_s"] is None


def test_gemini_engine_drops_turns_whose_audio_will_not_load(monkeypatch):
    def explode() -> bytes:
        raise OSError("file gone")

    broken = lab.PronunciationAudioSource(
        turn_index=1, transcript_text=TRANSCRIPT, byte_size=8_000, load_audio=explode
    )
    calls: list[str] = []
    monkeypatch.setattr(
        lab.gemini_service, "generate_content_with_audio_parts",
        lambda *a, **k: calls.append("called") or "[]",
    )
    result = lab.analyze_pronunciation_segments_detailed("key", [broken])
    assert calls == []
    assert result.blind_observations == []


# ── the Azure engine ─────────────────────────────────────────────────────────
@pytest.fixture
def azure_calls(monkeypatch):
    blind_replies: list = []
    assess_calls: list[str] = []
    assess_reply = {"value": None}

    def fake_blind(subscription_key, region, audio, mime_type="audio/wav", language="en-US"):
        reply = blind_replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def fake_assess(subscription_key, region, audio, reference_text,
                    mime_type="audio/wav", language="en-US"):
        assess_calls.append(reference_text)
        if assess_reply["value"] is None:
            raise RuntimeError("no details")
        return assess_reply["value"]

    monkeypatch.setattr(lab.azure_speech, "transcribe_blind", fake_blind)
    monkeypatch.setattr(lab.azure_speech, "assess_pronunciation", fake_assess)
    return blind_replies, assess_calls, assess_reply


def azure_blind(text: str, confidence: float, uncertain: list[str] | None = None):
    return lab.azure_speech.AzureBlindTranscription(text, confidence, uncertain or [])


def azure_evidence(word: str, accuracy: float = 40.0, error_type: str = "Mispronunciation"):
    return lab.azure_speech.AzurePronunciationEvidence(
        recognized_text="recognized",
        words=[lab.azure_speech.AzureWordEvidence(
            word=word, accuracy=accuracy, error_type=error_type,
            start_ms=100, end_ms=800, phonemes=[],
        )],
    )


@pytest.mark.parametrize("key, region", [("", "eastus"), ("k", ""), ("  ", "  ")])
def test_azure_engine_refuses_without_credentials(key, region):
    assert lab.analyze_pronunciation_segments_with_azure_detailed(
        key, region, [source(1, TRANSCRIPT)]
    ) == lab.PronunciationAnalysisResult()


def test_azure_engine_does_not_score_a_comfortable_turn(azure_calls):
    """The expensive reference-aware call is the one that can invent a finding."""
    blind_replies, assess_calls, _ = azure_calls
    blind_replies.append(azure_blind(TRANSCRIPT, 0.97))

    result = lab.analyze_pronunciation_segments_with_azure_detailed(
        "key", "eastus", [source(1, TRANSCRIPT)]
    )
    assert assess_calls == []
    assert result.corrections == []
    assert result.blind_observations[0].outcome == "comfortable"
    assert result.blind_model_used == "azure-speech-stt"
    assert result.diagnostic_model_used == ""


def test_azure_engine_scores_a_turn_the_blind_pass_struggled_with(azure_calls):
    blind_replies, assess_calls, assess_reply = azure_calls
    blind_replies.append(azure_blind(
        "I take meta pro lol twenty five milligrams daily", 0.60, ["metoprolol"]
    ))
    assess_reply["value"] = azure_evidence("metoprolol")

    result = lab.analyze_pronunciation_segments_with_azure_detailed(
        "key", "eastus", [source(1, TRANSCRIPT)]
    )
    assert assess_calls == [TRANSCRIPT]
    assert [c.corrected for c in result.corrections] == ["metoprolol"]
    assert result.diagnostic_model_used == "azure-pronunciation-assessment"


def test_azure_engine_skips_scoring_when_the_audio_could_not_be_assessed(azure_calls):
    """could_not_assess is not evidence of a pronunciation problem, just of bad audio."""
    blind_replies, assess_calls, _ = azure_calls
    blind_replies.append(azure_blind("", 0.10))

    result = lab.analyze_pronunciation_segments_with_azure_detailed(
        "key", "eastus", [source(1, TRANSCRIPT)]
    )
    assert assess_calls == []
    assert result.blind_observations[0].outcome == "could_not_assess"


def test_azure_engine_survives_a_failed_scoring_call(azure_calls):
    blind_replies, assess_calls, assess_reply = azure_calls
    blind_replies.append(azure_blind("I take something daily", 0.60, ["metoprolol"]))
    assess_reply["value"] = None  # the stub raises

    result = lab.analyze_pronunciation_segments_with_azure_detailed(
        "key", "eastus", [source(1, TRANSCRIPT)]
    )
    assert assess_calls == [TRANSCRIPT]
    assert result.corrections == []
    assert len(result.blind_observations) == 1


def test_azure_engine_rewrite_keeps_azures_evidence_and_only_takes_the_prose(
    azure_calls, monkeypatch
):
    blind_replies, _, assess_reply = azure_calls
    blind_replies.append(azure_blind(
        "I take meta pro lol twenty five milligrams daily", 0.60, ["metoprolol"]
    ))
    assess_reply["value"] = azure_evidence("metoprolol")
    monkeypatch.setattr(
        lab.gemini_service, "generate_content",
        lambda api_key, model, prompt: finding_json(1, "metoprolol", confidence=0.8),
    )

    result = lab.analyze_pronunciation_segments_with_azure_detailed(
        "key", "eastus", [source(1, TRANSCRIPT)], gemini_api_key="g",
    )
    correction = result.corrections[0]
    # Prose from the rewrite...
    assert "Slow down on that syllable." in correction.explanation
    # ...evidence still Azure's.
    assert correction.original.startswith("Blind listener did not reliably catch:")
    assert (correction.start_ms, correction.end_ms) == (100, 800)
    assert result.diagnostic_model_used.startswith("azure-pronunciation-assessment+gemini-text:")


def test_azure_engine_keeps_the_original_findings_when_the_rewrite_returns_nothing(
    azure_calls, monkeypatch
):
    blind_replies, _, assess_reply = azure_calls
    blind_replies.append(azure_blind(
        "I take meta pro lol twenty five milligrams daily", 0.60, ["metoprolol"]
    ))
    assess_reply["value"] = azure_evidence("metoprolol")
    monkeypatch.setattr(lab.gemini_service, "generate_content", lambda **k: "[]")

    result = lab.analyze_pronunciation_segments_with_azure_detailed(
        "key", "eastus", [source(1, TRANSCRIPT)], gemini_api_key="g",
    )
    assert [c.corrected for c in result.corrections] == ["metoprolol"]
    assert "The blind listener did not reliably identify this word." in \
        result.corrections[0].explanation


def test_azure_engine_survives_a_failed_rewrite(azure_calls, monkeypatch):
    blind_replies, _, assess_reply = azure_calls
    blind_replies.append(azure_blind(
        "I take meta pro lol twenty five milligrams daily", 0.60, ["metoprolol"]
    ))
    assess_reply["value"] = azure_evidence("metoprolol")

    def boom(**_kwargs):
        raise RuntimeError("gemini down")

    monkeypatch.setattr(lab.gemini_service, "generate_content", boom)
    result = lab.analyze_pronunciation_segments_with_azure_detailed(
        "key", "eastus", [source(1, TRANSCRIPT)], gemini_api_key="g",
    )
    assert [c.corrected for c in result.corrections] == ["metoprolol"]


def test_azure_engine_processes_turns_in_index_order(azure_calls):
    blind_replies, assess_calls, _ = azure_calls
    blind_replies.extend([
        azure_blind("first turn text", 0.95),
        azure_blind("second turn text", 0.95),
    ])
    result = lab.analyze_pronunciation_segments_with_azure_detailed(
        "key", "eastus", [source(4, "second turn text"), source(1, "first turn text")]
    )
    assert [o.turn_index for o in result.blind_observations] == [1, 4]


# ── the single-buffer entry point ────────────────────────────────────────────
def test_single_buffer_entry_refuses_tiny_audio_and_missing_keys(monkeypatch):
    monkeypatch.setattr(
        lab.gemini_service, "generate_content_with_audio_parts",
        lambda *a, **k: pytest.fail("must not call the provider"),
    )
    transcript = [{"role": "user", "text": "hello"}]
    assert lab.analyze_pronunciation("key", bytes(3_199), transcript) == []
    assert lab.analyze_pronunciation("", bytes(8_000), transcript) == []
    assert lab.analyze_pronunciation("key", bytes(8_000), [{"role": "model", "text": "x"}]) == []


def test_single_buffer_entry_joins_user_turns_and_labels_the_first(monkeypatch):
    seen: dict = {}

    def fake(api_key, model, audio_parts, prompt, response_schema=None, read_timeout_s=None):
        seen["prompt"] = prompt
        seen["label"] = audio_parts[0].label
        seen["mime"] = audio_parts[0].mime_type
        return "[]"

    monkeypatch.setattr(lab.gemini_service, "generate_content_with_audio_parts", fake)
    lab.analyze_pronunciation(
        "key", bytes(8_000),
        [{"role": "model", "text": "hi"},
         {"role": "user", "text": "first"},
         {"role": "user", "text": "second"}],
        sample_rate=24_000,
    )
    # Labelled with the first user turn's index in the FULL transcript.
    assert "[turn 1]" in seen["label"]
    assert "[turn 1]" in seen["prompt"]
    assert seen["mime"] == "audio/pcm;rate=24000"


def test_single_buffer_entry_truncates_to_the_request_cap(monkeypatch):
    seen: dict = {}

    def fake(api_key, model, audio_parts, prompt, response_schema=None, read_timeout_s=None):
        seen["size"] = len(audio_parts[0].audio)
        return "[]"

    monkeypatch.setattr(lab.gemini_service, "generate_content_with_audio_parts", fake)
    lab.analyze_pronunciation(
        "key", bytes(lab.MAX_AUDIO_BYTES + 5_000), [{"role": "user", "text": "hello"}]
    )
    assert seen["size"] == lab.MAX_AUDIO_BYTES
