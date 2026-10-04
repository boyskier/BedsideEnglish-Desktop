"""LOG-30 — the parts of the audio stores the golden vectors cannot reach.

`trim_edge_silence`, `slot_dir_name` and the quality analyzer are pinned to
Kotlin by `tests/golden/vectors/`. Everything here needs a `Context` on Android
— file layout, the byte caps, containment, the spool gate — so the Kotlin side
cannot export it from a JVM unit test. These expectations are read directly off
`voice/LearnerAudioStore.kt` and `voice/PronunciationAudioStore.kt` instead;
each one names the rule it is holding.
"""
import json
import os
import wave

import pytest

import config
from app.voice import learner_audio_store as store
from app.voice import pronunciation_audio_store as spool


@pytest.fixture
def base_dir(tmp_path, monkeypatch):
    """Point both stores at a temporary root (Android's `filesDir`/`cacheDir`)."""
    monkeypatch.setattr(config, "BASE_DIR", str(tmp_path))
    return tmp_path


def voiced_pcm(frames: int = 20, amplitude: int = 900) -> bytes:
    """`frames` × 20 ms of square wave, well above the silence threshold."""
    out = bytearray()
    for index in range(frames * 320):
        value = amplitude if (index // 4) % 2 == 0 else -amplitude
        out += (value & 0xFFFF).to_bytes(2, "little")
    return bytes(out)


def silence(frames: int = 20) -> bytes:
    return b"\x00" * (frames * 640)


# ── layout ───────────────────────────────────────────────────────────────────

def test_save_turn_writes_padded_name_under_the_session_directory(base_dir):
    clip = store.save_turn(12, 7, voiced_pcm())
    assert clip["relativePath"] == "learner_audio/session_12/turn_007.wav"
    assert os.path.isfile(os.path.join(base_dir, "learner_audio", "session_12", "turn_007.wav"))


def test_saved_clip_is_16khz_mono_pcm16(base_dir):
    store.save_turn(1, 0, voiced_pcm())
    with wave.open(os.path.join(base_dir, "learner_audio", "session_1", "turn_000.wav")) as handle:
        assert (handle.getnchannels(), handle.getsampwidth(), handle.getframerate()) == (1, 2, 16_000)


def test_relative_path_uses_forward_slashes_on_every_platform(base_dir):
    # Stored in the transcript and compared against Android's paths, so the
    # separator cannot follow os.sep.
    assert "\\" not in store.save_turn(3, 1, voiced_pcm())["relativePath"]


def test_drill_take_is_named_by_its_timestamp_so_takes_stay_ordered(base_dir):
    clip = store.save_drill_take("how are you feeling today", voiced_pcm(), recorded_at=1_700_000_000_123)
    assert clip["relativePath"] == (
        "learner_audio/drills/how_are_you_feeling_today_fb3e71c0/take_1700000000123.wav"
    )


def test_drill_takes_share_the_session_clip_root(base_dir):
    # One "save my voice clips" switch, one backup path, one containment check.
    store.save_drill_take("breathe in", voiced_pcm(), recorded_at=1)
    assert os.path.isdir(os.path.join(base_dir, "learner_audio", "drills"))


def test_blank_slot_id_saves_nothing(base_dir):
    assert store.save_drill_take("   ", voiced_pcm(), recorded_at=1) is None


# ── caps and trimming ────────────────────────────────────────────────────────

def test_silent_turn_is_not_saved_at_all(base_dir):
    assert store.save_turn(1, 0, silence()) is None
    assert not os.path.exists(os.path.join(base_dir, "learner_audio", "session_1"))


def test_turn_longer_than_the_cap_is_truncated_not_rejected(base_dir):
    # 130 s of speech against a 120 s ceiling: the learner keeps two minutes of
    # their turn rather than losing the recording entirely.
    clip = store.save_turn(1, 0, voiced_pcm(frames=130 * 50))
    assert clip["durationMs"] == store.MAX_TURN_SECONDS * 1_000


def test_duration_is_reported_for_the_trimmed_clip(base_dir):
    clip = store.save_turn(1, 0, silence(10) + voiced_pcm(5) + silence(10))
    # 5 voiced frames plus 180 ms of padding on each side.
    assert clip["durationMs"] == 100 + 180 + 180


# ── containment ──────────────────────────────────────────────────────────────

def test_resolve_returns_the_absolute_path_of_a_real_clip(base_dir):
    clip = store.save_turn(4, 2, voiced_pcm())
    assert store.resolve(clip["relativePath"]) == os.path.realpath(
        os.path.join(base_dir, "learner_audio", "session_4", "turn_002.wav")
    )


@pytest.mark.parametrize("path", [
    "",
    "   ",
    "../db/sessions.db",
    "learner_audio/../../.env",
    "data/cases/cardio/cardio_001.json",
])
def test_resolve_refuses_anything_outside_the_clip_root(base_dir, path):
    # These arrive from stored transcripts and setting blobs, which a learner can
    # edit; resolve is what stops one being handed to a delete.
    assert store.resolve(path) is None


def test_resolve_refuses_a_directory(base_dir):
    store.save_turn(5, 0, voiced_pcm())
    assert store.resolve("learner_audio/session_5") is None


def test_delete_clip_outside_the_root_is_a_no_op(base_dir):
    outside = base_dir / "keepme.txt"
    outside.write_text("untouched")
    store.delete_clip("keepme.txt")
    assert outside.read_text() == "untouched"


def test_delete_clip_removes_a_contained_clip(base_dir):
    clip = store.save_turn(6, 0, voiced_pcm())
    store.delete_clip(clip["relativePath"])
    assert store.resolve(clip["relativePath"]) is None


# ── transcript references ────────────────────────────────────────────────────

def test_deleting_a_session_removes_the_audio_its_transcript_names(base_dir):
    first = store.save_turn(9, 0, voiced_pcm())
    second = store.save_turn(9, 1, voiced_pcm())
    transcript = json.dumps([
        {"role": "user", "learner_audio_path": first["relativePath"]},
        {"role": "assistant"},
        {"role": "user", "learner_audio_path": second["relativePath"]},
    ])
    store.delete_audio_referenced_by(transcript)
    assert store.resolve(first["relativePath"]) is None
    assert store.resolve(second["relativePath"]) is None


@pytest.mark.parametrize("raw", ["", "   ", "not json", "{}", "null"])
def test_unreadable_transcript_names_no_audio(base_dir, raw):
    assert store.audio_paths_in_transcript(raw) == []


def test_non_object_turns_still_hold_their_slot(base_dir):
    # Android reads the array positionally; dropping the slot here would make the
    # two apps disagree about the same transcript.
    assert store.audio_paths_in_transcript('[{"learner_audio_path":"a"},5,{}]') == ["a", "", ""]


def test_delete_session_audio_clears_a_crashed_session(base_dir):
    # Desktop-only: a session that died before its transcript was written still
    # left clips behind, and nothing else would ever name them.
    store.save_turn(11, 0, voiced_pcm())
    store.save_turn(11, 1, voiced_pcm())
    store.delete_session_audio(11)
    assert not os.path.exists(os.path.join(base_dir, "learner_audio", "session_11"))


# ── pronunciation spool ──────────────────────────────────────────────────────

def test_spool_writes_a_wav_under_the_cache_root(base_dir):
    result = spool.spool_turn(3, 4, voiced_pcm(frames=40))
    assert result["quality"]["accepted"] is True
    assert result["file"].endswith(os.path.join("session_3", "turn_004.wav"))
    assert os.path.join("cache", "pronunciation_analysis") in result["file"]


def test_spool_refuses_audio_the_quality_gate_rejects(base_dir):
    # Loud enough to survive trimming, too far from the mic to read: the point of
    # the gate is that no API call is spent finding that out.
    result = spool.spool_turn(3, 0, voiced_pcm(frames=40, amplitude=300))
    assert result["file"] is None
    assert result["quality"]["reasonCode"] == "too_quiet"


def test_audio_below_the_trim_threshold_reads_as_no_audio_not_too_quiet(base_dir):
    # Trimming runs before the gate, so a turn quieter than the silence threshold
    # is gone by the time the analyzer sees it. Worth pinning: the two thresholds
    # are both 120, so nothing can ever reach the analyzer and fail on RMS alone.
    result = spool.spool_turn(3, 0, voiced_pcm(frames=40, amplitude=100))
    assert result["file"] is None
    assert result["quality"]["reasonCode"] == "no_audio"


def test_spool_refuses_audio_under_the_byte_floor(base_dir):
    result = spool.spool_turn(3, 0, voiced_pcm(frames=4))
    assert result["file"] is None


def test_spool_returns_the_verdict_even_when_it_writes_nothing(base_dir):
    # The caller shows the learner *why* the turn was skipped.
    result = spool.spool_turn(3, 0, silence())
    assert result["file"] is None
    assert result["quality"]["reasonCode"] == "no_audio"


def test_spool_negative_session_id_lands_in_session_0(base_dir):
    assert spool.session_dir(-5).endswith("session_0")


def test_spooled_wav_header_matches_the_bytes_that_follow(base_dir):
    result = spool.spool_turn(7, 0, voiced_pcm(frames=40))
    with wave.open(result["file"]) as handle:
        assert (handle.getnchannels(), handle.getsampwidth(), handle.getframerate()) == (1, 2, 16_000)
        assert handle.getnframes() * 2 == os.path.getsize(result["file"]) - 44


def test_cleanup_removes_the_session_spool(base_dir):
    spool.spool_turn(8, 0, voiced_pcm(frames=40))
    spool.cleanup_session(8)
    assert not os.path.exists(spool.session_dir(8))


def test_cleanup_of_an_absent_session_is_a_no_op(base_dir):
    spool.cleanup_session(404)
