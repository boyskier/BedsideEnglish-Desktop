import base64
import random
import wave
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.analysis.listening_drill import (
    choose_adaptive_drill,
    detect_repair_strategies,
    load_listening_drills,
    progress_summary,
    score_detail_recall,
    synthesize_listening_audio,
    validate_drill_bank,
)


def test_listening_bank_is_valid_and_substantial():
    drills = load_listening_drills()
    assert len(drills) >= 16
    assert validate_drill_bank(drills) == []
    assert {int(d["difficulty"]) for d in drills} >= {1, 2, 3, 4}


def test_every_ground_truth_transcript_scores_all_of_its_own_details():
    for drill in load_listening_drills():
        score = score_detail_recall(drill, drill["transcript"])
        assert score["details_correct"] == score["details_total"], drill["id"]


def test_exact_detail_scoring_accepts_spoken_variants():
    drill = load_listening_drills()[0]
    score = score_detail_recall(drill, "I heard gate B twelve and six forty.")
    assert score["details_correct"] == score["details_total"] == 2
    assert score["accuracy"] == 1.0


def test_exact_detail_scoring_rejects_negated_correct_value():
    drill = load_listening_drills()[0]
    score = score_detail_recall(drill, "It was not gate B twelve, but boarding was six forty.")
    assert score["details_correct"] == 1
    assert score["detail_results"][0]["correct"] is False


def test_exact_detail_scoring_rejects_uncertain_candidate_stuffing():
    drill = load_listening_drills()[0]
    score = score_detail_recall(
        drill, "Maybe B12 or D12, and either 6:40 or 7:40."
    )
    assert score["details_correct"] == 0
    assert {item["reason"] for item in score["detail_results"]} <= {
        "uncertain", "alternative_list",
    }


def test_exact_detail_scoring_understands_long_negation_scope_and_correction():
    drill = load_listening_drills()[0]
    rejected = score_detail_recall(
        drill, "I do not think it was gate B12, but boarding was 6:40."
    )
    corrected = score_detail_recall(
        drill, "It was not D12 but gate B12, and boarding was 6:40."
    )
    assert rejected["details_correct"] == 1
    assert rejected["detail_results"][0]["reason"] == "negated"
    assert corrected["details_correct"] == 2


def test_negation_scope_stops_at_sentence_or_semicolon_boundary():
    drill = load_listening_drills()[0]
    sentence = score_detail_recall(
        drill, "Not B12. The boarding time was 6:40."
    )
    semicolon = score_detail_recall(
        drill, "It was not B12; boarding was 6:40."
    )
    assert sentence["details_correct"] == 1
    assert semicolon["details_correct"] == 1
    assert sentence["detail_results"][1]["correct"] is True
    assert semicolon["detail_results"][1]["correct"] is True


def test_explicit_post_correction_retracts_the_first_candidate():
    drill = load_listening_drills()[0]
    score = score_detail_recall(
        drill, "B12, no, D12; boarding was six forty."
    )
    assert score["details_correct"] == 1
    assert score["detail_results"][0]["reason"] == "self_corrected"

    not_corrections = (
        "B12, sorry, boarding was 6:40.",
        "B12, no problem, boarding was 6:40.",
    )
    assert all(
        score_detail_recall(drill, answer)["details_correct"] == 2
        for answer in not_corrections
    )


def test_slash_can_separate_different_detail_fields():
    drill = load_listening_drills()[0]
    score = score_detail_recall(drill, "B12 / 6:40")
    assert score["details_correct"] == 2
    ambiguous = score_detail_recall(drill, "B12 / D12, 6:40")
    assert ambiguous["details_correct"] == 1
    assert ambiguous["detail_results"][0]["reason"] == "alternative_list"

    deadline = next(
        item for item in load_listening_drills()
        if item["id"] == "class_deadline"
    )
    two_word_fields = score_detail_recall(
        deadline, "Thursday noon / Monday morning"
    )
    assert two_word_fields["details_correct"] == 2


def test_relation_scoring_rejects_reversed_destination_and_name_value_mappings():
    drills = {drill["id"]: drill for drill in load_listening_drills()}

    correct_train = score_detail_recall(
        drills["train_platform_split"],
        "Front Brighton, rear Hove, platform five.",
    )
    reversed_train = score_detail_recall(
        drills["train_platform_split"],
        "Front Hove, rear Brighton, platform five.",
    )
    reversed_bill = score_detail_recall(
        drills["group_dinner_split"],
        "Lena owes 31, Marcus owes 26.50, and the tip is 12.",
    )

    assert correct_train["details_correct"] == 3
    assert reversed_train["details_correct"] == 1
    assert reversed_bill["details_correct"] == 1
    assert any(
        result["reason"] == "relation_mismatch"
        for result in reversed_train["detail_results"]
    )


def test_relation_scoring_accepts_value_before_explicit_relation_cue():
    drill = next(
        item for item in load_listening_drills()
        if item["id"] == "train_platform_split"
    )
    score = score_detail_recall(
        drill, "Brighton for front and Hove for rear, platform five."
    )
    assert score["details_correct"] == 3


def test_relation_self_correction_retracts_text_destination():
    drill = next(
        item for item in load_listening_drills()
        if item["id"] == "train_platform_split"
    )
    score = score_detail_recall(
        drill,
        "Front Brighton, no, Hove; rear Brighton; platform five.",
    )
    assert score["details_correct"] == 1
    assert score["detail_results"][0]["reason"] == "self_corrected"


def test_structured_detail_answers_bind_values_to_their_field():
    drill = next(
        item for item in load_listening_drills()
        if item["id"] == "train_platform_split"
    )
    correct = score_detail_recall(
        drill, {"front": "Brighton", "rear": "Hove", "platform": "5"},
    )
    reversed_values = score_detail_recall(
        drill, {"front": "Hove", "rear": "Brighton", "platform": "5"},
    )
    assert correct["details_correct"] == 3
    assert reversed_values["details_correct"] == 1

    bill = next(
        item for item in load_listening_drills()
        if item["id"] == "group_dinner_split"
    )
    decimal = score_detail_recall(
        bill, {"pair": "26.50", "marcus": "31", "tip": "12"},
    )
    assert decimal["details_correct"] == decimal["details_total"] == 3


def test_blank_structured_fields_fall_back_to_relation_aware_readback():
    drill = next(
        item for item in load_listening_drills()
        if item["id"] == "train_platform_split"
    )
    score = score_detail_recall(drill, {
        "front": "Brighton",
        "rear": "",
        "platform": "",
        "__free_text__": "Rear Hove, platform five.",
    })
    assert score["details_correct"] == 3


def test_repair_strategy_detection_supports_real_conversation_moves():
    found = detect_repair_strategies(
        "Sorry, could you say that again more slowly? Did you say gate B twelve?"
    )
    assert {"repeat", "slow", "confirm"}.issubset(found)


def test_adaptive_choice_obeys_explicit_difficulty_cap():
    drill = choose_adaptive_drill(
        load_listening_drills(), [], max_difficulty=2, rng=random.Random(7)
    )
    assert int(drill["difficulty"]) <= 2


def test_adaptive_due_status_uses_latest_attempt_only():
    now = datetime.now(timezone.utc)
    drills = [
        {"id": "a", "difficulty": 1, "receptive_tags": []},
        {"id": "b", "difficulty": 1, "receptive_tags": []},
    ]
    attempts = [
        {
            "drill_id": "a", "created_at": now.isoformat(),
            "next_due_at": (now + timedelta(days=5)).isoformat(),
        },
        {
            "drill_id": "a", "created_at": (now - timedelta(days=5)).isoformat(),
            "next_due_at": (now - timedelta(days=4)).isoformat(),
        },
        {
            "drill_id": "b", "created_at": now.isoformat(),
            "next_due_at": (now + timedelta(days=5)).isoformat(),
        },
    ]
    chosen = choose_adaptive_drill(drills, attempts, max_difficulty=1, rng=random.Random(2))
    # A has more practice and its latest attempt is not due, so it must not
    # receive a stale due bonus from the older row.
    assert chosen["id"] == "b"


def test_progress_summary_tracks_details_first_pass_and_weak_tags():
    summary = progress_summary([
        {
            "details_correct": 2, "details_total": 2, "first_pass_correct": True,
            "unaided_details_correct": 2, "unaided_details_total": 2,
            "unaided_accuracy": 1.0, "assisted_accuracy": None,
            "repair_count": 0, "skill_tags": ["times"],
        },
        {
            "details_correct": 0, "details_total": 2, "first_pass_correct": False,
            "unaided_details_correct": 0, "unaided_details_total": 2,
            "unaided_accuracy": 0.0, "assisted_accuracy": None,
            "repair_count": 2, "skill_tags": ["letters_numbers"],
        },
    ])
    assert summary["detail_accuracy"] == pytest.approx(0.5)
    assert summary["first_pass_successes"] == 1
    assert summary["repair_count"] == 2
    assert summary["weakest_tag"] == "letters_numbers"


def test_assisted_recall_does_not_raise_mastery_or_adaptive_difficulty():
    drills = [
        {"id": "easy", "difficulty": 1, "receptive_tags": ["times"]},
        {"id": "hard", "difficulty": 2, "receptive_tags": ["times"]},
    ]
    attempts = [
        {
            "drill_id": "easy", "details_correct": 2, "details_total": 2,
            "unaided_accuracy": None, "assisted_details_correct": 2,
            "assisted_details_total": 2, "assisted_accuracy": 1.0,
            "replay_count": 1, "skill_tags": ["times"],
        }
        for _ in range(20)
    ]

    chosen = choose_adaptive_drill(drills, attempts, rng=random.Random(3))
    summary = progress_summary(attempts)

    assert chosen["id"] == "easy"
    assert summary["details_total"] == 0
    assert summary["assisted_details_total"] == 40
    assert summary["tag_mastery"] == {}


def test_post_commit_reveal_does_not_erase_explicit_unaided_evidence():
    summary = progress_summary([{
        "details_correct": 2,
        "details_total": 2,
        "unaided_details_correct": 2,
        "unaided_details_total": 2,
        "unaided_accuracy": 1.0,
        "assisted_accuracy": None,
        "reveal_count": 1,
        "skill_tags": ["times"],
    }])
    assert summary["unaided_accuracy"] == 1.0
    assert summary["tag_mastery"] == {"times": 1.0}


def test_recorded_source_loads_local_wav(tmp_path):
    path = tmp_path / "clip.wav"
    pcm = b"\x01\x00" * 100
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(pcm)
    drill = {
        "source": {"type": "recorded", "audio_path": str(path), "license": "test"}
    }
    loaded, rate, metadata = synthesize_listening_audio(drill, "us", "natural")
    assert loaded == pcm
    assert rate == 16000
    assert metadata["source"] == "recorded"


def test_gemini_tts_prompt_is_exact_script_and_result_is_cached(tmp_path, monkeypatch):
    pytest.importorskip("google.genai")
    from google import genai

    pcm = b"\x02\x00" * 120
    calls = []

    class _Interactions:
        def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(output_audio=SimpleNamespace(data=base64.b64encode(pcm).decode()))

    fake_client = SimpleNamespace(interactions=_Interactions())
    monkeypatch.setattr(genai, "Client", lambda api_key: fake_client)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    drill = {
        "id": "cache-test",
        "context": "At a station",
        "transcript": "The last train leaves at eleven twenty.",
        "source": {"type": "generated_tts", "license": "test"},
    }

    first, rate, first_meta = synthesize_listening_audio(
        drill, "uk", "fast", "Kore", cache_dir=str(tmp_path)
    )
    second, second_rate, second_meta = synthesize_listening_audio(
        drill, "uk", "fast", "Kore", cache_dir=str(tmp_path)
    )
    assert first == second == pcm
    assert rate == second_rate == 24000
    assert len(calls) == 1
    assert drill["transcript"] in calls[0]["input"]
    assert "Do not add, remove, or paraphrase words" in calls[0]["input"]
    assert first_meta["source"] == "gemini_tts"
    assert second_meta["source"] == "gemini_tts_cache"
