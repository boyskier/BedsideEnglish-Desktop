"""LOG-05 — the speaking judges' orchestration, which the vectors cannot reach.

The pure parts (both parsers, all four prompts, the audio caps) are pinned to
Kotlin by `tests/golden/vectors/speaking_judge_*.golden.json`.

What is left is everything that makes a provider call, plus a handful of members
Kotlin keeps `private` or inlines. Two rules matter more than the rest and are
tested hardest:

* **the coaching call cannot change the verdict.** Pass/fail comes from the blind
  listener plus the local comparator; a coach only rewrites the advice. If a
  coaching failure or a coaching "pass" could flip the result, the whole
  blind-first design would be decorative.
* **a cloze phrase is graded on its fixed frame only.** "Hello, my name is ___."
  is not a missing word plus an added name; it is a frame the learner fills.

Provider calls are stubbed. Expectations are read off
`analysis/SpeakingAttemptJudge.kt` and `analysis/SpokenReviewJudge.kt`.
"""
from __future__ import annotations

import json

import pytest

from app.analysis import intelligibility_assessment as intelligibility
from app.analysis import speaking_judge as judge_mod
from app.api import azure_speech

TARGET = "I'm going to listen to your heart now."
CLOZE = "Hello, my name is ___, and I'll be your doctor today."


def audio(size: int = judge_mod.MIN_AUDIO_BYTES) -> bytes:
    return bytes(size)


def blind_reply(heard: str, comprehensibility: int = 5, confidence: float = 0.95,
                uncertain: list[str] | None = None, critical_clear: bool = True) -> str:
    return json.dumps({
        "heard_transcript": heard,
        "uncertain_words": uncertain or [],
        "comprehensibility": comprehensibility,
        "critical_items_clear": critical_clear,
        "confidence": confidence,
    })


def coaching_reply(feedback: str, focus: list[str] | None = None, verdict: str = "retry") -> str:
    return json.dumps({
        "verdict": verdict, "feedback": feedback, "focus_words": focus or [],
    })


@pytest.fixture
def gemini(monkeypatch):
    """Scripted replies for `generate_content_with_audio`, plus a call log."""
    calls: list[dict] = []
    replies: list = []

    def fake(api_key, model, audio_bytes, sample_rate, prompt, mime_type=None):
        calls.append({
            "model": model, "prompt": prompt, "audio": audio_bytes, "sample_rate": sample_rate,
        })
        if not replies:
            raise AssertionError("unexpected extra provider call")
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(judge_mod.gemini_service, "generate_content_with_audio", fake)
    return calls, replies


# ── refusals that never reach a provider ─────────────────────────────────────
@pytest.mark.parametrize("api_key, target, expected", [
    ("", TARGET, "Gemini API key is not set"),
    ("   ", TARGET, "Gemini API key is not set"),
    ("key", "", "Gemini API key is not set"),
])
def test_judge_refuses_missing_inputs(gemini, api_key, target, expected):
    calls, _ = gemini
    assert judge_mod.judge(api_key, "m", audio(), target) is None
    assert judge_mod.last_failure_reason() == expected
    assert calls == []


def test_judge_refuses_audio_that_is_too_short(gemini):
    calls, _ = gemini
    assert judge_mod.judge("key", "m", audio(judge_mod.MIN_AUDIO_BYTES - 1), TARGET) is None
    assert judge_mod.last_failure_reason() == "Recording was too short to judge"
    assert calls == []


def test_judge_refuses_a_phrase_with_no_fixed_words(gemini):
    """A phrase that is nothing but a blank has no frame to grade."""
    calls, _ = gemini
    assert judge_mod.judge("key", "m", audio(), "___") is None
    assert judge_mod.last_failure_reason() == "This phrase has no fixed words to grade"
    assert calls == []


# ── the blind pass decides ───────────────────────────────────────────────────
def test_a_comfortable_blind_result_passes_and_skips_coaching(gemini):
    calls, replies = gemini
    replies.append(blind_reply(TARGET))

    result = judge_mod.judge("key", "m", audio(), TARGET)

    assert len(calls) == 1                      # no coaching call at all
    assert result.pass_ is True
    assert result.outcome == intelligibility.COMFORTABLE
    assert result.feedback == "The blind listener heard the intended message comfortably."
    assert judge_mod.last_failure_reason() is None


def test_the_blind_prompt_never_contains_the_target(gemini):
    calls, replies = gemini
    replies.append(blind_reply(TARGET))
    judge_mod.judge("key", "m", audio(), TARGET)
    assert TARGET not in calls[0]["prompt"]
    assert "You do NOT have a" in calls[0]["prompt"]


def test_an_unparseable_blind_reply_is_a_failure_not_a_verdict(gemini):
    calls, replies = gemini
    replies.append("I heard something but I'm not sure.")
    assert judge_mod.judge("key", "m", audio(), TARGET) is None
    assert judge_mod.last_failure_reason() == "Gemini response wasn't a valid blind transcript"


def test_a_provider_failure_returns_none_and_records_why(gemini):
    calls, replies = gemini
    replies.append(RuntimeError("socket closed"))
    assert judge_mod.judge("key", "m", audio(), TARGET) is None
    assert "socket closed" in judge_mod.last_failure_reason()


# ── coaching can change the words, never the verdict ─────────────────────────
def test_coaching_runs_only_when_the_attempt_fell_short(gemini):
    calls, replies = gemini
    replies.extend([
        blind_reply("I'm going to listen to your hard now", comprehensibility=3,
                    confidence=0.6, uncertain=["heart"], critical_clear=False),
        coaching_reply("Lengthen the vowel in heart.", ["heart"]),
    ])
    result = judge_mod.judge("key", "m", audio(), TARGET)

    assert len(calls) == 2
    assert TARGET in calls[1]["prompt"]        # the coach may see the target
    assert result.pass_ is False
    assert result.feedback == "Lengthen the vowel in heart."
    assert "heart" in result.focus_words


def test_a_coaching_pass_cannot_flip_a_failed_verdict(gemini):
    """The coach's own verdict field is ignored: only the comparator decides."""
    calls, replies = gemini
    replies.extend([
        blind_reply("something else entirely", comprehensibility=2, confidence=0.5,
                    critical_clear=False),
        coaching_reply("Sounded great!", [], verdict="pass"),
    ])
    result = judge_mod.judge("key", "m", audio(), TARGET)
    assert result.pass_ is False


def test_a_coaching_failure_leaves_the_verdict_and_falls_back_to_automatic_text(gemini):
    calls, replies = gemini
    replies.extend([
        blind_reply("I'm going to listen to your hard now", comprehensibility=3,
                    confidence=0.6, uncertain=["heart"], critical_clear=False),
        RuntimeError("coach unavailable"),
    ])
    result = judge_mod.judge("key", "m", audio(), TARGET)

    assert result is not None
    assert result.pass_ is False
    assert result.feedback in judge_mod._AUTOMATIC_FEEDBACK.values()
    assert judge_mod.last_failure_reason() is None


def test_a_blank_coaching_feedback_falls_back_to_automatic_text(gemini):
    calls, replies = gemini
    replies.extend([
        blind_reply("hard now", comprehensibility=2, confidence=0.6, critical_clear=False),
        coaching_reply("   ", ["heart"]),
    ])
    result = judge_mod.judge("key", "m", audio(), TARGET)
    assert result.feedback in judge_mod._AUTOMATIC_FEEDBACK.values()


# ── cloze phrases ────────────────────────────────────────────────────────────
def test_a_cloze_phrase_is_graded_on_its_frame_only(gemini):
    """The blank is the learner's own words; filling it must not read as a
    missing word plus an added meaning-critical item."""
    calls, replies = gemini
    replies.append(blind_reply("Hello, my name is Doctor Kim, and I'll be your doctor today.",
                               comprehensibility=5, confidence=0.95))
    result = judge_mod.judge("key", "m", audio(), CLOZE)
    assert result.pass_ is True


def test_the_coach_sees_the_cloze_described_not_quoted(gemini):
    calls, replies = gemini
    replies.extend([
        blind_reply("mumble", comprehensibility=2, confidence=0.5, critical_clear=False),
        coaching_reply("Speak up.", []),
    ])
    judge_mod.judge("key", "m", audio(), CLOZE)
    assert "___" not in calls[1]["prompt"]


# ── strict mode ──────────────────────────────────────────────────────────────
def test_strict_mode_bandlimits_the_audio_before_the_listener_hears_it(gemini):
    """Strict asks "would this survive a phone call?" with a phone-shaped signal,
    not as a harsher opinion about a clean one."""
    calls, replies = gemini
    replies.append(blind_reply(TARGET))
    clean = bytes(range(256)) * 40           # >= MIN_AUDIO_BYTES, not silence
    judge_mod.judge("key", "m", clean, TARGET, strict=True)
    assert calls[0]["audio"] != clean
    assert len(calls[0]["audio"]) == len(clean)


def test_non_strict_mode_sends_the_audio_untouched(gemini):
    calls, replies = gemini
    replies.append(blind_reply(TARGET))
    clean = bytes(range(256)) * 40
    judge_mod.judge("key", "m", clean, TARGET, strict=False)
    assert calls[0]["audio"] == clean


def test_audio_is_capped_before_it_is_sent(gemini):
    calls, replies = gemini
    replies.append(blind_reply(TARGET))
    judge_mod.judge("key", "m", audio(judge_mod.MAX_AUDIO_BYTES + 1_000), TARGET)
    assert len(calls[0]["audio"]) == judge_mod.MAX_AUDIO_BYTES


# ── the Azure path ───────────────────────────────────────────────────────────
@pytest.fixture
def azure(monkeypatch):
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

    monkeypatch.setattr(judge_mod.azure_speech, "transcribe_blind", fake_blind)
    monkeypatch.setattr(judge_mod.azure_speech, "assess_pronunciation", fake_assess)
    return blind_replies, assess_calls, assess_reply


def az_blind(text: str, confidence: float, uncertain: list[str] | None = None):
    return azure_speech.AzureBlindTranscription(text, confidence, uncertain or [])


@pytest.mark.parametrize("key, region", [("", "eastus"), ("k", ""), ("  ", "  ")])
def test_azure_judge_refuses_without_credentials(key, region):
    assert judge_mod.judge_with_azure(key, region, "", "m", audio(), TARGET) is None


def test_azure_judge_does_not_score_a_comfortable_attempt(azure):
    blind_replies, assess_calls, _ = azure
    blind_replies.append(az_blind(TARGET, 0.97))

    result = judge_mod.judge_with_azure("k", "eastus", "", "m", audio(), TARGET)

    assert assess_calls == []
    assert result.pass_ is True
    assert result.outcome == intelligibility.COMFORTABLE


def test_azure_judge_does_not_score_unassessable_audio(azure):
    blind_replies, assess_calls, _ = azure
    blind_replies.append(az_blind("", 0.05))

    result = judge_mod.judge_with_azure("k", "eastus", "", "m", audio(), TARGET)

    assert assess_calls == []
    assert result.outcome == intelligibility.COULD_NOT_ASSESS
    # The Azure path words this line without "blind": the listener is a real
    # recognizer, not a model playing one.
    assert result.feedback.startswith("The listener could not assess")


def test_azure_judge_uses_the_specialist_tip_when_no_coach_is_configured(azure):
    blind_replies, assess_calls, assess_reply = azure
    blind_replies.append(az_blind("I'm going to listen to your hard now", 0.60, ["heart"]))
    assess_reply["value"] = azure_speech.AzurePronunciationEvidence(
        recognized_text="recognized",
        words=[azure_speech.AzureWordEvidence(
            word="heart", accuracy=40.0, error_type="Mispronunciation",
            start_ms=100, end_ms=800, phonemes=[],
        )],
    )

    result = judge_mod.judge_with_azure("k", "eastus", "", "m", audio(), TARGET)

    assert assess_calls  # the specialist ran
    assert result.pass_ is False
    assert "blind listener" in result.feedback.lower()
    assert "heart" in result.focus_words


def test_azure_judge_survives_a_failed_specialist_call(azure):
    blind_replies, assess_calls, assess_reply = azure
    blind_replies.append(az_blind("hard now", 0.60, ["heart"]))
    assess_reply["value"] = None  # the stub raises

    result = judge_mod.judge_with_azure("k", "eastus", "", "m", audio(), TARGET)
    assert result is not None
    assert result.pass_ is False


def test_azure_judge_records_its_own_failure_prefix(azure):
    blind_replies, _, _ = azure
    blind_replies.append(RuntimeError("region unreachable"))
    assert judge_mod.judge_with_azure("k", "eastus", "", "m", audio(), TARGET) is None
    assert judge_mod.last_failure_reason().startswith("Azure Speech: ")


# ── redo and transfer ────────────────────────────────────────────────────────
def test_redo_refuses_without_a_target(gemini):
    calls, _ = gemini
    assert judge_mod.judge_redo("key", "m", audio(), "  ", "old") is None
    assert calls == []


def test_redo_asks_about_the_old_mistake_and_the_target(gemini):
    calls, replies = gemini
    replies.append(coaching_reply("Good, the tense landed.", [], verdict="pass"))
    result = judge_mod.judge_redo(
        "key", "m", audio(), "I went to the hospital yesterday.", "I go hospital yesterday"
    )
    assert "I go hospital yesterday" in calls[0]["prompt"]
    assert "I went to the hospital yesterday." in calls[0]["prompt"]
    assert result.pass_ is True


def test_redo_reports_an_unparseable_reply(gemini):
    calls, replies = gemini
    replies.append("nope")
    assert judge_mod.judge_redo("key", "m", audio(), "target", "old") is None
    assert judge_mod.last_failure_reason() == "Gemini response wasn't a valid judgment"


@pytest.mark.parametrize("scenario, target", [("", "t"), ("s", ""), ("   ", "t")])
def test_transfer_refuses_without_both_a_scenario_and_a_target(gemini, scenario, target):
    calls, _ = gemini
    assert judge_mod.judge_transfer("key", "m", audio(), scenario, target, "old") is None
    assert calls == []


def test_transfer_asks_for_a_new_sentence_in_a_new_situation(gemini):
    calls, replies = gemini
    replies.append(coaching_reply("You used it naturally.", [], verdict="pass"))
    result = judge_mod.judge_transfer(
        "key", "m", audio(),
        "A patient asks why their medication changed.",
        "I went to the hospital yesterday.", "I go hospital yesterday",
    )
    assert "TRANSFER drill" in calls[0]["prompt"]
    assert "A patient asks why their medication changed." in calls[0]["prompt"]
    assert result.pass_ is True


# ── members Kotlin inlines ───────────────────────────────────────────────────
def test_focus_words_drop_the_comparators_none_marker():
    """`(none)` means "expected nothing here" — never a word to practise."""
    differences = [{"type": "time", "expected": "(none)", "heard": "daily"}]
    assert judge_mod.merge_focus_words(differences, [], []) == ["daily"]


def test_focus_words_keep_evidence_order_and_cap_at_three():
    differences = [{"type": "dose", "expected": "twenty", "heard": "fifty"}]
    merged = judge_mod.merge_focus_words(differences, ["coach"], ["uncertain"])
    assert merged == ["twenty", "fifty", "coach"]


def test_focus_words_are_deduplicated():
    differences = [{"type": "dose", "expected": "same", "heard": "same"}]
    assert judge_mod.merge_focus_words(differences, ["same"], ["same"]) == ["same"]


def test_the_two_focus_filters_agree_in_practice():
    """`judge` filters blanks out of the differences before concatenating;
    `judge_with_azure` filters the concatenation. Both parsers already drop blank
    focus and uncertain words, so the two orders cannot currently disagree — the
    flag exists so the port stays faithful if that ever stops being true."""
    differences = [{"type": "dose", "expected": "twenty", "heard": None}]
    strict_first = judge_mod.merge_focus_words(
        differences, ["coach"], ["unsure"], filter_blanks_from_differences=True
    )
    filtered_last = judge_mod.merge_focus_words(
        differences, ["coach"], ["unsure"], filter_blanks_from_differences=False
    )
    assert strict_first == filtered_last == ["twenty", "coach", "unsure"]


@pytest.mark.parametrize("outcome, expected_start", [
    (intelligibility.COMFORTABLE, "The blind listener heard"),
    (intelligibility.EFFORTFUL, "The message was partly understood"),
    (intelligibility.CRITICAL_MISMATCH, "A meaning-critical word"),
    (intelligibility.COULD_NOT_ASSESS, "The blind listener could not assess"),
])
def test_automatic_feedback_texts(outcome, expected_start):
    assert judge_mod.automatic_feedback(outcome).startswith(expected_start)


def test_azure_could_not_assess_has_its_own_wording():
    gemini_text = judge_mod.automatic_feedback(intelligibility.COULD_NOT_ASSESS)
    azure_text = judge_mod.automatic_feedback(intelligibility.COULD_NOT_ASSESS, azure=True)
    assert gemini_text != azure_text
    assert azure_text.startswith("The listener could not assess")


def test_reference_for_splits_cloze_from_plain():
    reference, open_ended = judge_mod.reference_for(CLOZE)
    assert open_ended is True
    assert "___" not in reference
    reference, open_ended = judge_mod.reference_for("  " + TARGET + "  ")
    assert open_ended is False
    assert reference == TARGET


def test_focus_block_wording():
    assert judge_mod.focus_block_for("").startswith("There is no preselected sound target")
    assert judge_mod.focus_block_for("r/l").startswith("Earlier coaching focus")


def test_azure_focus_block_leads_with_specialist_evidence():
    assert judge_mod.azure_focus_block("", "") == \
        "No additional specialist sound detail was available."
    block = judge_mod.azure_focus_block("tip here", "hint here")
    assert block.index("Specialist speech evidence") < block.index("Earlier coaching hypothesis")
