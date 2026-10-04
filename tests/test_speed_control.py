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


# ── LOG-29c ──────────────────────────────────────────────────────────────────

def test_finish_trims_the_synthetic_padding_it_fed_itself():
    """The desktop is ahead of Android here, and this is what holds it there.

    `finish()` pushes ~125 ms of silence through so WSOLA can emit its last
    speech frame, then trims that padding back off. `WsolaStretcher.finish`
    returns it untrimmed — its own comment says "just return as is (simpler in
    Kotlin)" — so the golden vector for this call is marked legacy in
    tests/golden/provenance.py rather than copied. Without this test the
    desktop could quietly adopt Kotlin's shortcut and nobody would notice
    except a learner waiting an eighth of a second for their turn.
    """
    stretcher = StreamingTimeStretcher(RATE)
    stretcher.set_speed(1.5)
    speech = make_sine(0.4)
    body = stretcher.process(speech)
    tail = stretcher.finish()

    padding_samples = max(1, RATE // 8)
    assert len(tail) // 2 < padding_samples, "the synthetic silence came back out"
    if tail:
        trailing = struct.unpack(f"<{len(tail) // 2}h", tail)
        # Trimming keeps 10 ms past the last audible sample; nothing beyond it.
        assert max(abs(v) for v in trailing[-max(1, RATE // 100):]) < 3000
    assert len(body) > 0


def test_speed_snaps_to_hundredths():
    """`pos` advances by `hop * speed` every hop, so an unsnapped speed walks
    away from the other app's over the length of one turn."""
    stretcher = StreamingTimeStretcher(RATE)
    stretcher.set_speed(1.333333)
    assert stretcher.speed == pytest.approx(1.33)
    # float32 decides this one: 1.005 * 100 is exactly 100.5 in float32 and
    # 100.49999999999999 in float64, and Kotlin multiplies in float32.
    stretcher.set_speed(1.005)
    assert stretcher.speed == pytest.approx(1.01)


def test_nan_speed_is_ignored_rather_than_stored():
    """NaN survives both clamps and would poison `pos` for the whole session."""
    stretcher = StreamingTimeStretcher(RATE)
    stretcher.set_speed(1.25)
    stretcher.set_speed(float("nan"))
    assert stretcher.speed == pytest.approx(1.25)


def test_a_non_positive_sample_rate_is_refused():
    """Otherwise `max(32, int(0 * 0.015))` yields a geometry unrelated to the stream."""
    for rate in (0, -16_000):
        with pytest.raises(ValueError):
            StreamingTimeStretcher(rate)


@pytest.mark.parametrize("rate,hop,tol", [
    (24_000, 360, 180), (16_000, 240, 120), (8_000, 120, 60),
    (7_999, 39, 19), (4_000, 20, 10), (1_000, 8, 4),
])
def test_geometry_scales_finer_below_8_khz(rate, hop, tol):
    """Below 8 kHz the millisecond figures round down to a handful of samples."""
    stretcher = StreamingTimeStretcher(rate)
    assert (stretcher._hop, stretcher._frame, stretcher._tol) == (hop, 2 * hop, tol)


def test_the_hop_and_tolerance_floors_are_unreachable_above_8_khz():
    """Documented, not defended: at 8 kHz the products are already 120 and 60.

    Both floors are dead in the branch that carries them. They are kept because
    Kotlin carries them too — pinning the fact rather than silently diverging.
    """
    assert 8_000 * 0.015 > 32
    assert 8_000 * 0.0075 > 16


def test_streamed_output_matches_a_single_shot_within_a_frame():
    """It is a streaming stretcher; a caller that only ever feeds it whole
    utterances never exercises the buffer it keeps between chunks."""
    speech = make_sine(0.5)
    whole = StreamingTimeStretcher(RATE)
    whole.set_speed(1.5)
    single = whole.process(speech)

    chunked = StreamingTimeStretcher(RATE)
    chunked.set_speed(1.5)
    step = (len(speech) // 7) // 2 * 2
    streamed = b"".join(
        chunked.process(speech[offset:offset + step])
        for offset in range(0, len(speech), step)
    )
    assert abs(len(streamed) - len(single)) <= chunked._frame * 2
