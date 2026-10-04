"""LOG-30 — short-lived WAV spool for post-session pronunciation analysis.

Port of Android `voice/PronunciationAudioStore.kt`.

These files are not the learner's keepsake recordings (that is
:mod:`app.voice.learner_audio_store`) — they are working copies handed to the
pronunciation analyzer and deleted straight after. They never enter the
transcript or the database, and they live under a cache directory so an
interrupted run leaves nothing a learner has to clean up themselves.

A turn is spooled only if :mod:`app.analysis.pronunciation_audio_quality`
accepts it. Sending audio the gate already knows is unreadable would spend an
API call to be told what the samples said for free.
"""
from __future__ import annotations

import os
import struct
from typing import Any

import config
from app.analysis import pronunciation_audio_quality
from app.voice.learner_audio_store import (
    BYTES_PER_SAMPLE,
    MAX_TURN_BYTES,
    SAMPLE_RATE,
    trim_edge_silence,
)

CACHE_DIR = "pronunciation_analysis"
MIN_PCM_BYTES = 3_200


def cache_root() -> str:
    """Absolute path of the spool root. Mirrors Android's `cacheDir/...`."""
    return os.path.join(config.BASE_DIR, "cache", CACHE_DIR)


def session_dir(session_id: int) -> str:
    return os.path.join(cache_root(), f"session_{max(session_id, 0)}")


def turn_file_name(transcript_index: int) -> str:
    """`turn_007.wav` — Kotlin pads the rendered string, so a negative index
    renders as `turn_0-1.wav`. Same rule as the learner store's own names."""
    return f"turn_{str(transcript_index).rjust(3, '0')}.wav"


def wav_header(pcm_bytes: int) -> bytes:
    """44-byte canonical PCM16 mono WAV header.

    Written by hand rather than through :mod:`wave` because the spooled file is
    streamed out in two writes, and because these bytes are a parity surface:
    Android builds the same header field by field.
    """
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + pcm_bytes,
        b"WAVE",
        b"fmt ",
        16,
        1,                                  # PCM
        1,                                  # mono
        SAMPLE_RATE,
        SAMPLE_RATE * BYTES_PER_SAMPLE,     # byte rate
        BYTES_PER_SAMPLE,                   # block align
        16,                                 # bits per sample
        b"data",
        pcm_bytes,
    )


def spool_turn(session_id: int, transcript_index: int, raw_pcm: bytes) -> dict[str, Any]:
    """Trim, gate, and spool one learner turn.

    Returns `{"file": <path or None>, "quality": {...}}`. The quality verdict is
    returned even when nothing was written — the caller shows the learner *why*
    a turn was skipped, which is the whole point of gating before the API call.
    """
    bounded = raw_pcm[:MAX_TURN_BYTES] if len(raw_pcm) > MAX_TURN_BYTES else raw_pcm
    pcm = trim_edge_silence(bounded)
    quality = pronunciation_audio_quality.analyze(pcm, SAMPLE_RATE)
    if len(pcm) < MIN_PCM_BYTES or not quality["accepted"]:
        return {"file": None, "quality": quality}

    directory = session_dir(session_id)
    os.makedirs(directory, exist_ok=True)
    output = os.path.join(directory, turn_file_name(transcript_index))
    try:
        with open(output, "wb") as handle:
            handle.write(wav_header(len(pcm)))
            handle.write(pcm)
    except OSError:
        try:
            os.remove(output)
        except OSError:
            pass
        return {"file": None, "quality": quality}
    return {"file": output, "quality": quality}


def save_turn(session_id: int, transcript_index: int, raw_pcm: bytes) -> str | None:
    return spool_turn(session_id, transcript_index, raw_pcm)["file"]


def cleanup_session(session_id: int) -> None:
    """Delete a session's spool. Called after analysis and after a cancel.

    Only the directory's own file children are removed — a broad recursive
    delete rooted at a path built from an id is not worth the blast radius.
    """
    directory = session_dir(session_id)
    if not os.path.isdir(directory):
        return
    for entry in os.listdir(directory):
        target = os.path.join(directory, entry)
        if os.path.isfile(target):
            try:
                os.remove(target)
            except OSError:
                pass
    try:
        os.rmdir(directory)
    except OSError:
        pass
