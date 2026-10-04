"""Deterministic, offline pre-flight gate for learner audio.

Port of Android `analysis/PronunciationAudioQuality.kt`.

**Scope note.** The ledger files this module under LOG-04 (Pronunciation Lab),
but `PronunciationAudioStore.spool_turn` — LOG-30 — refuses a turn whose audio
this analyzer rejects, and LOG-04 lists LOG-30 as its prerequisite. Leaving the
analyzer for LOG-04 would have meant shipping the store with its only gate
stubbed out, so it was ported here instead; LOG-04 keeps the other four
pronunciation files. See docs/parity/PARITY_LEDGER.md LOG-30.

Nothing here leaves the device: it answers "is this recording worth sending for
analysis?" from the samples alone, so a learner is told to move closer to the
microphone *before* an API call is spent on a recording no model could read.
"""
from __future__ import annotations

import math
from typing import Any

# Stable reason codes. The UI maps these to localized "what to do about it"
# hints, which is why the code is carried alongside the English prose rather
# than parsed back out of it.
REASON_NO_AUDIO = "no_audio"
REASON_TOO_SHORT = "too_short"
REASON_TOO_QUIET = "too_quiet"
REASON_CLIPPED = "clipped"
REASON_BROADBAND_NOISE = "broadband_noise"
REASON_NO_SPEECH = "no_speech"
REASON_LOW_SNR = "low_snr"

BYTES_PER_SAMPLE = 2
FRAME_MS = 20
MIN_DURATION_MS = 350
MIN_PEAK = 500
MIN_RMS = 120.0
MAX_CLIPPING_RATIO = 0.02
MIN_VOICED_RATIO = 0.10
MIN_SNR_DB = 7.0

_CLIPPING_MAGNITUDE = 32_500


def _quality(
    accepted: bool,
    duration_ms: int,
    rms: float,
    peak: int,
    voiced_frame_ratio: float,
    clipping_ratio: float,
    estimated_snr_db: float,
    reason: str | None = None,
    reason_code: str | None = None,
) -> dict[str, Any]:
    """One quality verdict, in Android's field order.

    A dict rather than a dataclass so the golden vectors compare field for field
    against the Kotlin data class without a projection step.
    """
    return {
        "accepted": accepted,
        "durationMs": duration_ms,
        "rms": rms,
        "peak": peak,
        "voicedFrameRatio": voiced_frame_ratio,
        "clippingRatio": clipping_ratio,
        "estimatedSnrDb": estimated_snr_db,
        "reason": reason,
        "reasonCode": reason_code,
    }


def _rejected(reason: str, reason_code: str) -> dict[str, Any]:
    return _quality(False, 0, 0.0, 0, 0.0, 0.0, 0.0, reason, reason_code)


def _percentile(sorted_values: list[float], fraction: float) -> float:
    """Android's `percentile`: index into the sorted list, no interpolation."""
    if not sorted_values:
        return 0.0
    last_index = len(sorted_values) - 1
    index = int(last_index * fraction)
    return sorted_values[max(0, min(index, last_index))]


def analyze(pcm: bytes, sample_rate: int = 16_000) -> dict[str, Any]:
    usable = len(pcm) - (len(pcm) % BYTES_PER_SAMPLE)
    if usable < BYTES_PER_SAMPLE or sample_rate <= 0:
        return _rejected("No usable microphone audio was captured.", REASON_NO_AUDIO)

    samples: list[int] = []
    # Accumulated as a float, in sample order, because Kotlin's `sumSquares` is a
    # Double. Summing exact ints and converting at the end would round
    # differently and drift the golden vectors by the last decimal.
    sum_squares = 0.0
    peak = 0
    clipped = 0
    zero_crossings = 0
    previous = 0
    for byte_index in range(0, usable, BYTES_PER_SAMPLE):
        sample = int.from_bytes(pcm[byte_index:byte_index + 2], "little", signed=True)
        if samples and (previous < 0) != (sample < 0):
            zero_crossings += 1
        samples.append(sample)
        previous = sample
        magnitude = abs(sample)
        if magnitude > peak:
            peak = magnitude
        if magnitude >= _CLIPPING_MAGNITUDE:
            clipped += 1
        sum_squares += float(sample) * sample

    count = len(samples)
    duration_ms = count * 1_000 // sample_rate
    rms = math.sqrt(sum_squares / count)
    clipping_ratio = clipped / count
    zero_crossing_rate = zero_crossings / count

    frame_samples = max(sample_rate * FRAME_MS // 1_000, 1)
    frame_rms: list[float] = []
    for start in range(0, count, frame_samples):
        frame = samples[start:start + frame_samples]
        frame_sum = 0.0
        for value in frame:
            frame_sum += float(value) * value
        frame_rms.append(math.sqrt(frame_sum / len(frame)))
    frame_rms.sort()

    noise = max(_percentile(frame_rms, 0.2), 20.0)
    speech = max(_percentile(frame_rms, 0.85), noise)
    has_measurable_noise_floor = speech >= noise * 1.8
    voiced_threshold = max(220.0, noise * 2.5)
    if has_measurable_noise_floor:
        voiced_ratio = sum(1 for value in frame_rms if value >= voiced_threshold) / len(frame_rms)
    elif rms >= MIN_RMS:
        # A short, continuously voiced word may contain no silence from which to
        # estimate a floor. Treat it as voiced and let the model judge it rather
        # than inventing a bad SNR.
        voiced_ratio = 1.0
    else:
        voiced_ratio = 0.0
    snr = 20.0 * math.log10((speech + 1.0) / (noise + 1.0)) if has_measurable_noise_floor else 99.0

    reason: str | None
    reason_code: str | None
    if duration_ms < MIN_DURATION_MS:
        reason = "The learner turn was too short for reliable pronunciation analysis."
        reason_code = REASON_TOO_SHORT
    elif peak < MIN_PEAK or rms < MIN_RMS:
        reason = "The microphone signal was too quiet; move closer or check microphone gain."
        reason_code = REASON_TOO_QUIET
    elif clipping_ratio > MAX_CLIPPING_RATIO:
        reason = "The microphone signal clipped; move farther from the microphone."
        reason_code = REASON_CLIPPED
    elif not has_measurable_noise_floor and zero_crossing_rate > 0.35:
        reason = "The recording was dominated by steady broadband noise rather than clear speech."
        reason_code = REASON_BROADBAND_NOISE
    elif voiced_ratio < MIN_VOICED_RATIO:
        reason = "Too little clear speech was detected in this learner turn."
        reason_code = REASON_NO_SPEECH
    elif snr < MIN_SNR_DB:
        reason = ("Background noise or speaker echo was too strong for reliable "
                  "pronunciation feedback.")
        reason_code = REASON_LOW_SNR
    else:
        reason = None
        reason_code = None

    return _quality(
        accepted=reason is None,
        duration_ms=duration_ms,
        rms=rms,
        peak=peak,
        voiced_frame_ratio=voiced_ratio,
        clipping_ratio=clipping_ratio,
        estimated_snr_db=snr,
        reason=reason,
        reason_code=reason_code,
    )
