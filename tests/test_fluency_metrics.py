"""Tests for app.analysis.fluency_metrics (Task A)."""
import pytest
from app.analysis.fluency_metrics import compute_fluency_metrics, add_wpm, fluency_grade


# ── Empty / guard cases ────────────────────────────────────────────────────────

def test_empty_transcript_returns_empty():
    assert compute_fluency_metrics([]) == {}


def test_no_user_turns_returns_empty():
    transcript = [
        {"role": "patient", "text": "Hello how are you?"},
        {"role": "patient", "text": "Tell me about the pain."},
    ]
    assert compute_fluency_metrics(transcript) == {}


def test_empty_user_text_returns_empty():
    transcript = [{"role": "user", "text": ""}]
    assert compute_fluency_metrics(transcript) == {}


# ── Word count ─────────────────────────────────────────────────────────────────

def test_user_word_count():
    transcript = [
        {"role": "patient", "text": "Hello doctor."},
        {"role": "user", "text": "Hello I am Dr Smith nice to meet you today"},
    ]
    fm = compute_fluency_metrics(transcript)
    assert fm["user_word_count"] == 10
    assert fm["user_turn_count"] == 1
    assert fm["avg_turn_length"] == 10.0


# ── Filler rate ────────────────────────────────────────────────────────────────

def test_filler_rate_detection():
    transcript = [
        {"role": "user", "text": "um so I think um the patient has you know chest pain"},
    ]
    fm = compute_fluency_metrics(transcript)
    # "um" (×2), "so", "you know" = 4 fillers in 10 words → 40%
    assert fm["filler_count"] >= 3
    assert fm["filler_rate"] > 0
    assert fm["filler_density"] == fm["filler_rate"]


def test_no_fillers():
    transcript = [
        {"role": "user", "text": "The patient presents with chest pain and shortness of breath"},
    ]
    fm = compute_fluency_metrics(transcript)
    assert fm["filler_count"] == 0
    assert fm["filler_rate"] == 0.0


# ── Talk-time ratio ────────────────────────────────────────────────────────────

def test_talk_time_ratio():
    transcript = [
        {"role": "patient", "text": "one two"},       # 2 words
        {"role": "user", "text": "one two three four"}, # 4 words
    ]
    fm = compute_fluency_metrics(transcript)
    # ratio = 4 / (4+2) = 0.667
    assert abs(fm["talk_time_ratio"] - 4/6) < 0.01


def test_full_talk_time():
    transcript = [{"role": "user", "text": "one two three"}]
    fm = compute_fluency_metrics(transcript)
    assert fm["talk_time_ratio"] == 1.0


# ── Very short turns ───────────────────────────────────────────────────────────

def test_very_short_turn_count():
    transcript = [
        {"role": "user", "text": "yes"},           # 1 word — very short
        {"role": "user", "text": "I see"},          # 2 words — very short
        {"role": "user", "text": "okay I think the patient has chest pain and"},  # >3
    ]
    fm = compute_fluency_metrics(transcript)
    assert fm["very_short_turn_count"] == 2


# ── Confidence band labels (never letter grades) ──────────────────────────────

def test_confidence_band_finding_voice():
    transcript = [
        {"role": "user", "text": "yes"},
        {"role": "user", "text": "um okay"},
        {"role": "user", "text": "I"},
    ]
    fm = compute_fluency_metrics(transcript)
    assert fm["confidence_band"] == "finding your voice"
    # Ensure no letter grade leaks
    band = fm["confidence_band"]
    for forbidden in ("A1", "A2", "B1", "B2", "C1", "C2"):
        assert forbidden not in band


def test_confidence_band_speaking_freely():
    # 15 decent-length turns, low fillers
    turns = [{"role": "user", "text": "The patient presents with severe chest pain"}] * 10
    fm = compute_fluency_metrics(turns)
    assert fm["confidence_band"] in ("speaking freely", "warming up")


def test_confidence_band_never_letter_grade():
    transcript = [{"role": "user", "text": "hello " * 30}]
    fm = compute_fluency_metrics(transcript)
    band = fm["confidence_band"]
    for forbidden in ("A1", "A2", "B1", "B2", "C1", "C2", "fail", "Fail"):
        assert forbidden not in band


# ── Timestamp-based WPM ───────────────────────────────────────────────────────

def test_wpm_from_timestamps():
    import time
    now = time.time()
    transcript = [
        {"role": "patient", "text": "hello", "ts": now},
        {"role": "user", "text": "hello nice to meet you doctor", "ts": now + 10},
        {"role": "patient", "text": "tell me", "ts": now + 15},
        {"role": "user", "text": "the patient has chest pain", "ts": now + 25},
    ]
    fm = compute_fluency_metrics(transcript)
    assert fm["words_per_minute"] is not None
    # 5+5=10 words over 25-10=15 seconds → 10/15*60=40 wpm (approx)
    assert fm["words_per_minute"] > 0


def test_wpm_none_without_timestamps():
    transcript = [
        {"role": "patient", "text": "Hello"},
        {"role": "user", "text": "Hello I am Dr Smith"},
    ]
    fm = compute_fluency_metrics(transcript)
    assert fm["words_per_minute"] is None


# ── avg_response_gap_seconds ──────────────────────────────────────────────────

def test_avg_response_gap():
    import time
    now = time.time()
    transcript = [
        {"role": "patient", "text": "hello", "ts": now},
        {"role": "user",    "text": "hello",  "ts": now + 3},
        {"role": "patient", "text": "tell me", "ts": now + 6},
        {"role": "user",    "text": "okay",    "ts": now + 8},
    ]
    fm = compute_fluency_metrics(transcript)
    # gap1 = 3, gap2 = 2 → avg = 2.5
    assert fm["avg_response_gap_seconds"] is not None
    assert abs(fm["avg_response_gap_seconds"] - 2.5) < 0.1


# ── add_wpm fallback ──────────────────────────────────────────────────────────

def test_add_wpm_fallback():
    fm = {"user_word_count": 60}
    add_wpm(fm, 60)
    assert fm["words_per_minute"] == 60.0
    assert fm["wpm"] == 60.0


def test_add_wpm_does_not_overwrite_existing():
    fm = {"user_word_count": 60, "words_per_minute": 99.0}
    add_wpm(fm, 60)
    assert fm["words_per_minute"] == 99.0
    assert fm["wpm"] == 99.0


# ── fluency_grade ─────────────────────────────────────────────────────────────

def test_fluency_grade_fluent():
    label, color = fluency_grade({"words_per_minute": 120, "filler_rate": 3})
    assert label == "Fluent"


def test_fluency_grade_developing():
    label, color = fluency_grade({"words_per_minute": 90, "filler_rate": 8})
    assert label == "Developing"


def test_fluency_grade_needs_work():
    label, color = fluency_grade({"words_per_minute": 60, "filler_rate": 20})
    assert label == "Needs Work"


# ── Warmup case data file ─────────────────────────────────────────────────────

def test_warmup_case_loads():
    import json, os
    import config
    path = os.path.join(config.get_base_dir(), "data", "cases", "foundations", "warmup_chat.json")
    with open(path, encoding="utf-8") as f:
        case = json.load(f)
    assert case.get("persona_override"), "warmup_chat.json must have persona_override"
    assert case.get("kickoff_text"), "warmup_chat.json must have kickoff_text"
    assert case.get("no_score") is True, "warmup_chat.json must have no_score: true"
    assert case.get("id") == "warmup_chat"


# ── narrator turns (LOG-27 finding 17, prerequisite of LOG-13) ────────────────

def test_scene_change_narration_is_not_partner_speech():
    """A "[SCENE CHANGE]" line was spoken by nobody.

    Counting it as partner speech made the learner's talk-time ratio fall
    *because* they accepted a scene change — the one thing that should not cost
    them. Latent until LOG-13 lands, pinned now so it cannot regress into it.
    """
    from app.analysis.fluency_metrics import compute_fluency_metrics

    without = compute_fluency_metrics([
        {"role": "user", "text": "I would like to order a coffee please"},
        {"role": "patient", "text": "Sure, what size?"},
    ])
    with_narration = compute_fluency_metrics([
        {"role": "user", "text": "I would like to order a coffee please"},
        {"role": "narrator", "text": "[SCENE CHANGE] You step up to the counter."},
        {"role": "patient", "text": "Sure, what size?"},
    ])
    assert with_narration["talk_time_ratio"] == without["talk_time_ratio"]


def test_narration_does_not_open_a_response_gap():
    """The gap metric is "how long after the partner spoke did you answer".

    A stage direction is not the partner speaking, so it must not start a clock
    the learner is then judged against.
    """
    from app.analysis.fluency_metrics import compute_fluency_metrics

    metrics = compute_fluency_metrics([
        {"role": "patient", "text": "What brings you in?", "ts": 100.0},
        {"role": "user", "text": "I have had chest pain since yesterday", "ts": 102.0},
        {"role": "narrator", "text": "[SCENE CHANGE] Later, in the ward.", "ts": 200.0},
        {"role": "user", "text": "It is a bit better now thank you", "ts": 260.0},
    ])
    # Only the real partner turn at t=100 counts: a 2 s gap, not the 60 s that
    # the narration would have manufactured.
    assert metrics["avg_response_gap_seconds"] == 2.0
