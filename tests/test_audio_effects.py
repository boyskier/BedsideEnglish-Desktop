import math
import struct

import pytest

from app.voice.audio_effects import NOISE_PROFILES, apply_environment, measure_pcm


RATE = 24000


def _sine(seconds=0.5, frequency=260.0):
    count = int(seconds * RATE)
    values = [int(12000 * math.sin(2 * math.pi * frequency * i / RATE)) for i in range(count)]
    return struct.pack(f"<{count}h", *values)


@pytest.mark.parametrize("profile", list(NOISE_PROFILES))
def test_environment_profiles_preserve_length_and_avoid_clipping(profile):
    pcm = _sine()
    changed = apply_environment(pcm, RATE, profile, seed="same-drill")
    measurement = measure_pcm(changed, RATE)
    assert len(changed) == len(pcm)
    assert measurement["duration_seconds"] == pytest.approx(0.5)
    assert measurement["clipped_samples"] == 0


def test_environment_noise_is_reproducible_for_same_drill():
    pcm = _sine()
    first = apply_environment(pcm, RATE, "cafe", seed="airport_gate_time")
    second = apply_environment(pcm, RATE, "cafe", seed="airport_gate_time")
    other = apply_environment(pcm, RATE, "cafe", seed="different-drill")
    assert first == second
    assert first != other


def test_clean_profile_is_bit_exact():
    pcm = _sine()
    assert apply_environment(pcm, RATE, "clean", seed="anything") == pcm

