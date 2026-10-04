"""LOG-29b — shared microphone loudness reading.

Port of Android `voice/MicLevel.kt`.

Deliberately its own module rather than a helper inside one recorder. Android
keeps this function in its own file because **two** meters read it — the live
session's forwarded-audio level (`VoiceManager`) and the push-to-talk recorder
(`AttemptRecorder`) — and both have to answer the same question, "is the app
hearing me right now?", with the same sensitivity. A second copy calibrated
differently would make one meter lie without ever raising an error.

LOG-30 pulled the function into ``attempt_recorder.py`` because that was its
only caller at the time. LOG-29g brings the live-session meter over, which is
the second caller, so it lives here now and the recorder re-exports it.
"""
from __future__ import annotations

import math

# RMS of 16-bit PCM that reads as a full meter. Tuned to a firm speaking voice,
# well below the 32767 clipping ceiling, so ordinary speech fills most of the bar.
MIC_LEVEL_FULL_SCALE = 6000.0


def pcm16_rms(pcm: bytes) -> float:
    """Root-mean-square amplitude of 16-bit little-endian mono PCM, unscaled.

    The raw number, because three desktop callers need it as such: the
    "mic seems dead" warning compares it against
    :data:`~app.voice.session_safety.QUIET_MIC_RMS_THRESHOLD`, the diagnostic
    payload records it, and the bar ladders step on it.

    A trailing odd byte is dropped rather than zero-padded: a half sample is not
    a sample, and padding it would read as a spurious quiet frame. An empty or
    single-byte chunk reads 0.0.
    """
    index = 0
    sum_squares = 0.0
    count = 0
    while index + 1 < len(pcm):
        sample = int.from_bytes(pcm[index:index + 2], "little", signed=True)
        sum_squares += float(sample) * sample
        count += 1
        index += 2
    if count == 0:
        return 0.0
    return math.sqrt(sum_squares / count)


def mic_level_from_rms(rms: float) -> float:
    """The 0..1 meter reading for an RMS a caller already measured.

    Separate from :func:`pcm16_mic_level` so a caller holding the raw value does
    not rescan the buffer to draw its bar — and, more to the point, so it cannot
    quietly invent a second curve while doing so.
    """
    # Map RMS onto 0..1 against the full scale, then sqrt to lift quieter speech
    # so the wave still visibly moves without background hiss pinning the floor.
    normalized = min(max(rms / MIC_LEVEL_FULL_SCALE, 0.0), 1.0)
    return math.sqrt(normalized)


def pcm16_mic_level(pcm: bytes) -> float:
    """Normalized 0..1 loudness of one chunk of 16-bit little-endian mono PCM.

    An empty or single-byte chunk reads 0.0, so a silent or echo-suppressed
    chunk flattens the meter on its own.
    """
    return mic_level_from_rms(pcm16_rms(pcm))
