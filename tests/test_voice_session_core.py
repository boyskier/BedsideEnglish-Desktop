"""LOG-29a — the voice-core surface the vectors cannot reach.

`tests/golden/vectors/voice_session_core.golden.json` pins 69 cases against
Kotlin, driven by a fake clock: the turn state machine, the echo tail, the
quiet-mic timer, model-id hygiene, delta assembly and the voice catalog. All 24
deliberate mutations of these three modules fail at least one of them.

Left here: the allocation contract, and concurrency. Neither can cross a vector —
one is about object identity and the other about two threads.
"""
from __future__ import annotations

import threading

import pytest

from app.voice import realtime_protocol as rp, voice_catalog as vc
from app.voice.session_safety import VoiceSessionSafety, should_start_live_microphone


def safety(**kwargs) -> VoiceSessionSafety:
    return VoiceSessionSafety(now_nanos=lambda: 0, **kwargs)


# ── the allocation contract ─────────────────────────────────────────────────
def test_a_suppressed_chunk_is_never_the_caller_s_buffer():
    """Identity is the signal, not a flag.

    Callers decide whether a chunk belongs in pronunciation capture by asking
    whether they got their own object back. Returning a copy of the real audio
    when suppressing would send substituted silence to the analyzer as if the
    learner had spoken it.
    """
    state = safety()
    state.start_session()
    chunk = b"\x10\x20" * 32
    assert state.prepare_mic_chunk(chunk) is chunk
    state.mark_ai_audio_started()
    suppressed = state.prepare_mic_chunk(chunk)
    assert suppressed is not chunk
    assert suppressed == bytes(len(chunk))


def test_the_silence_buffer_is_reused_across_callbacks():
    """One allocation per size, not one per microphone callback.

    At 16 kHz this runs tens of times a second for the whole time the model is
    speaking; a fresh buffer each time is garbage the audio thread pays for.
    """
    state = safety()
    state.start_session()
    state.mark_ai_audio_started()
    chunk = b"\x10\x20" * 32
    first = state.prepare_mic_chunk(chunk)
    second = state.prepare_mic_chunk(chunk)
    assert first is second


def test_a_different_chunk_size_gets_its_own_silence():
    state = safety()
    state.start_session()
    state.mark_ai_audio_started()
    small = state.prepare_mic_chunk(b"\x01\x02")
    large = state.prepare_mic_chunk(b"\x01\x02" * 64)
    assert len(small) == 2 and len(large) == 128
    assert small == bytes(2) and large == bytes(128)


def test_emergency_mute_returns_silence_of_the_same_length():
    assert VoiceSessionSafety.emergency_mute(b"\xff" * 40) == bytes(40)
    assert VoiceSessionSafety.emergency_mute(b"") == b""


def test_an_odd_length_chunk_does_not_break_the_peak_meter():
    """PCM16 frames are two bytes; a trailing odd byte is a partial sample."""
    state = safety()
    state.start_session()
    state.prepare_mic_chunk(b"\x00\x40" * 16 + b"\x7f")
    assert state.peak_mic_rms() > 0


def test_a_chunk_too_short_to_hold_a_sample_is_ignored():
    state = safety()
    state.start_session()
    state.prepare_mic_chunk(b"\x7f")
    assert state.peak_mic_rms() == 0.0


# ── concurrency ─────────────────────────────────────────────────────────────
def test_the_state_machine_survives_the_two_threads_it_actually_has():
    """Capture runs on the audio thread; turn boundaries on the UI thread.

    Not a race detector — a deterministic pass here proves nothing about
    interleavings. It does prove the lock is re-entrant and that no method
    assumes it is the only one running, which is what a plain `Lock` and a
    nested call would break.
    """
    state = VoiceSessionSafety()
    state.start_session()
    errors: list[BaseException] = []

    def capture() -> None:
        try:
            for _ in range(400):
                state.prepare_mic_chunk(b"\x00\x40" * 16)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def turns() -> None:
        try:
            for _ in range(400):
                state.mark_ai_audio_started()
                state.mark_ai_turn_complete_if_active()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=capture), threading.Thread(target=turns)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not errors
    assert all(not thread.is_alive() for thread in threads)


# ── the no-microphone path ──────────────────────────────────────────────────
@pytest.mark.parametrize("is_mock,api_key,expected", [
    (False, "AIzaSyKey", True),
    (True, "AIzaSyKey", False),
    (False, "", False),
    (True, "", False),
])
def test_typed_demo_is_a_strict_no_microphone_path(is_mock, api_key, expected):
    assert should_start_live_microphone(is_mock, api_key) is expected


# ── catalog invariants the vectors see one case of at a time ───────────────
def test_every_catalog_voice_name_is_unique():
    """A duplicate name would make the deterministic pick ambiguous."""
    for provider in ("gemini", "openai"):
        names = [voice.name for voice in vc.voices_for(provider)]
        assert len(names) == len(set(names)), provider


def test_both_pools_offer_both_genders():
    """A gender-constrained pick silently falls back to the full pool when the
    filter empties it — which would quietly ignore the case's stated gender."""
    for provider in ("gemini", "openai"):
        genders = {voice.gender for voice in vc.voices_for(provider)}
        assert genders == set(vc.VoiceGender), provider


def test_a_constrained_pick_actually_respects_the_constraint():
    for provider in ("gemini", "openai"):
        for gender in vc.VoiceGender:
            for seed in ("a", "drill-1", "case_017|uk"):
                assert vc.voice_for_key(provider, seed, gender).gender is gender


def test_the_deterministic_pick_does_not_depend_on_the_process():
    """Python's own hash() is salted per process, so using it would give a
    different narrator on every launch for the same cached clip."""
    assert vc.voice_for_key("gemini", "drill-7|uk|female").name == \
        vc.voice_for_key("gemini", "drill-7|uk|female").name
    assert vc._java_string_hash("") == 0
    assert vc._java_string_hash("a") == 97


def test_random_voice_stays_inside_the_pool():
    pool = {voice.name for voice in vc.voices_for("gemini")}
    for _ in range(50):
        assert vc.random_voice("gemini").name in pool
        assert vc.random_voice("gemini", vc.VoiceGender.FEMALE).gender is vc.VoiceGender.FEMALE


def test_gender_constraint_accepts_an_already_parsed_case():
    assert vc.gender_constraint_for("encounter", {"gender": "female"}) is vc.VoiceGender.FEMALE


# ── transcript buffer invariants ────────────────────────────────────────────
def test_the_buffer_is_bounded():
    """A provider that never sends a final marker must not grow this forever."""
    buffer = rp.TurnTranscriptBuffer()
    for _ in range(200):
        buffer.append("x" * 1000)
    assert len(buffer.take()) == rp.MAX_TURN_TRANSCRIPT_CHARS


def test_taking_twice_does_not_repeat_the_turn():
    buffer = rp.TurnTranscriptBuffer()
    buffer.append("Hello")
    assert buffer.take() == "Hello"
    assert buffer.take() == ""
