"""Tests for the pitch-preserving playback speed control (WSOLA stretcher)."""
import math
import struct

import pytest

from app.voice.speed_control import StreamingTimeStretcher

RATE = 24000


def make_sine(seconds: float, freq: float = 220.0, rate: int = RATE) -> bytes:
    n = int(seconds * rate)
    samples = [int(12000 * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)]
    return struct.pack(f"<{n}h", *samples)


def feed_in_chunks(stretcher: StreamingTimeStretcher, data: bytes, chunk_bytes: int = 3200) -> bytes:
    out = b""
    for i in range(0, len(data), chunk_bytes):
        out += stretcher.process(data[i:i + chunk_bytes])
    return out


def test_unity_speed_is_passthrough():
    st = StreamingTimeStretcher(RATE)
    data = make_sine(0.5)
    out = feed_in_chunks(st, data)
    assert out == data


@pytest.mark.parametrize("speed", [0.6, 0.75, 1.25, 1.5, 2.0])
def test_output_duration_scales_inversely_with_speed(speed):
    st = StreamingTimeStretcher(RATE)
    st.set_speed(speed)
    data = make_sine(2.0)
    out = feed_in_chunks(st, data)
    expected = len(data) / speed
    # WSOLA holds back <40 ms of lookahead; allow 10 % tolerance.
    assert abs(len(out) - expected) < expected * 0.10, (
        f"speed={speed}: got {len(out)} bytes, expected ~{expected:.0f}"
    )


def test_output_is_valid_pcm16():
    st = StreamingTimeStretcher(RATE)
    st.set_speed(1.5)
    out = feed_in_chunks(st, make_sine(1.0))
    assert len(out) % 2 == 0
    assert len(out) > 0


def test_speed_clamped_to_bounds():
    st = StreamingTimeStretcher(RATE)
    st.set_speed(99)
    assert st.speed == st.MAX_SPEED
    st.set_speed(0.01)
    assert st.speed == st.MIN_SPEED
    st.set_speed("garbage")  # must not raise
    assert st.speed == st.MIN_SPEED


def test_reset_clears_state():
    st = StreamingTimeStretcher(RATE)
    st.set_speed(1.5)
    st.process(make_sine(0.2))
    st.reset()
    # After reset the next chunk behaves like a fresh stream.
    out = st.process(make_sine(0.2))
    assert isinstance(out, bytes)


def test_finish_flushes_tail_and_resets_turn_state():
    st = StreamingTimeStretcher(RATE)
    st.set_speed(1.5)
    data = make_sine(0.25)
    first = st.process(data) + st.finish()
    second = st.process(data) + st.finish()
    assert first == second
    assert len(first) > 0


def test_live_speed_change_mid_stream():
    st = StreamingTimeStretcher(RATE)
    st.set_speed(2.0)
    st.process(make_sine(0.5))
    st.set_speed(0.75)  # user drags the slider mid-session
    out = st.process(make_sine(0.5))
    assert len(out) > 0


def test_stretched_audio_preserves_pitch_roughly():
    """The dominant frequency should stay ~the same after stretching (that's
    the whole point vs plain resampling)."""
    np = pytest.importorskip("numpy")
    freq = 330.0
    st = StreamingTimeStretcher(RATE)
    st.set_speed(1.5)
    out = feed_in_chunks(st, make_sine(2.0, freq=freq))
    samples = np.frombuffer(out, dtype=np.int16).astype(np.float64)
    spectrum = np.abs(np.fft.rfft(samples * np.hanning(len(samples))))
    dominant = np.argmax(spectrum) * RATE / len(samples)
    assert abs(dominant - freq) < 15, f"dominant frequency drifted to {dominant:.1f} Hz"


def test_audio_player_applies_speed(monkeypatch):
    """AudioPlayer.play() should buffer roughly len/speed bytes when sped up."""
    from app.voice.audio_io import AudioPlayer

    player = AudioPlayer(RATE)
    # Don't open a real stream in tests.
    monkeypatch.setattr(player, "ensure_alive", lambda: None)
    player.set_speed(2.0)
    data = make_sine(1.0)
    player.play(data)
    assert player.buffered_bytes < len(data) * 0.65
    assert player.buffered_bytes > len(data) * 0.35


def test_audio_player_streams_sped_up_turn_before_completion(monkeypatch):
    """Gemini speed must add milliseconds of jitter, not a whole-turn wait."""
    from app.voice.audio_io import AudioPlayer

    player = AudioPlayer(RATE)
    monkeypatch.setattr(player, "ensure_alive", lambda: None)
    player.set_speed(1.25)
    data = make_sine(0.5)
    chunk_bytes = RATE // 10 * 2
    emitted_before_done = False
    for i in range(0, len(data), chunk_bytes):
        player.play(data[i:i + chunk_bytes])
        if player.buffered_bytes:
            emitted_before_done = True
            break
    assert emitted_before_done


def test_audio_player_finish_turn_flushes_short_sped_up_reply(monkeypatch):
    from app.voice.audio_io import AudioPlayer

    player = AudioPlayer(RATE)
    monkeypatch.setattr(player, "ensure_alive", lambda: None)
    player.set_speed(1.25)
    player.play(make_sine(0.05))
    before = player.buffered_bytes
    player.finish_turn()
    assert player.buffered_bytes > before


def test_audio_player_complete_turn_flushes_tail_and_keeps_turns_separate(monkeypatch):
    """Buffered Live turns must not share the streaming WSOLA lookahead."""
    from app.voice.audio_io import AudioPlayer

    player = AudioPlayer(RATE)
    monkeypatch.setattr(player, "ensure_alive", lambda: None)
    data = make_sine(1.0)
    player.play_complete(data, speed=2.0)
    first_size = player.buffered_bytes
    player.play_complete(data, speed=2.0)
    second_size = player.buffered_bytes - first_size
    assert first_size == second_size
    assert len(data) * 0.45 < first_size < len(data) * 0.55
