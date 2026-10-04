"""LOG-30 — the learner's own voice, kept so they can hear it again.

Port of Android `voice/LearnerAudioStore.kt`.

Two kinds of recording live under one root: session turns
(`learner_audio/session_<id>/turn_<nnn>.wav`) and short practice takes that
belong to a drill slot rather than a session
(`learner_audio/drills/<slot>/take_<recordedAt>.wav`). Keeping them together is
deliberate — one "save my voice clips" switch, one backup path, and one
containment check in :func:`resolve` covers both without special cases.

**Deliberate difference from Android: the container.** Android encodes AAC/M4A
through `MediaCodec` because phone storage is scarce. The Python standard
library has no AAC encoder, and adding a binary dependency to write clips a
learner plays back locally is a poor trade on a desktop, so these are 16 kHz
mono PCM WAV. Everything the parity vectors cover — silence trimming, the
duration and byte caps, the directory layout, the containment rule — is
identical; only the bytes inside the file differ. Recorded in
docs/parity/PARITY_LEDGER.md LOG-30.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
import wave
from typing import Any

import config

SAMPLE_RATE = 16_000
MAX_TURN_SECONDS = 120
BYTES_PER_SAMPLE = 2

AUDIO_DIR = "learner_audio"
DRILL_DIR = "drills"

# Transcript key holding a turn's clip path. Android's name, kept so a transcript
# means the same thing in both apps; the desktop's older `audio_path` key is
# still read for playback of sessions recorded before this item.
TRANSCRIPT_AUDIO_KEY = "learner_audio_path"

_SILENCE_FRAME_MS = 20
_SILENCE_RMS_THRESHOLD = 120.0
_EDGE_PADDING_MS = 180

MAX_TURN_BYTES = SAMPLE_RATE * BYTES_PER_SAMPLE * MAX_TURN_SECONDS

_NON_SLUG = re.compile(r"[^a-z0-9]+")


def audio_root() -> str:
    """Absolute path of the clip root. Mirrors Android's `filesDir/learner_audio`."""
    return os.path.join(config.BASE_DIR, AUDIO_DIR)


def trim_edge_silence(pcm: bytes) -> bytes:
    """Drop leading and trailing silence, keeping a short pad around the speech.

    The pad matters: cutting exactly at the first voiced frame clips the attack
    of the first consonant, which is precisely the part a learner is trying to
    hear themselves make.
    """
    usable_size = len(pcm) - (len(pcm) % BYTES_PER_SAMPLE)
    if usable_size <= 0:
        return b""
    samples_per_frame = SAMPLE_RATE * _SILENCE_FRAME_MS // 1_000
    bytes_per_frame = samples_per_frame * BYTES_PER_SAMPLE
    padding_bytes = (SAMPLE_RATE * _EDGE_PADDING_MS // 1_000) * BYTES_PER_SAMPLE

    first_voiced = -1
    last_voiced_end = -1
    frame_start = 0
    while frame_start < usable_size:
        frame_end = min(usable_size, frame_start + bytes_per_frame)
        sum_squares = 0
        samples = 0
        index = frame_start
        while index + 1 < frame_end:
            sample = int.from_bytes(pcm[index:index + 2], "little", signed=True)
            sum_squares += sample * sample
            samples += 1
            index += 2
        rms = 0.0 if samples == 0 else math.sqrt(sum_squares / samples)
        if rms >= _SILENCE_RMS_THRESHOLD:
            if first_voiced < 0:
                first_voiced = frame_start
            last_voiced_end = frame_end
        frame_start = frame_end

    if first_voiced < 0:
        return b""
    start = max(first_voiced - padding_bytes, 0)
    start -= start % 2
    end = min(last_voiced_end + padding_bytes, usable_size)
    end -= end % 2
    return pcm[start:end]


def _java_string_hash(text: str) -> int:
    """Java's `String.hashCode()`, as an unsigned 32-bit value.

    Ported rather than replaced by a Python hash so a slot recorded on the phone
    and the same slot on the desktop land in the same folder name. Java hashes
    UTF-16 code units, so an emoji counts as its two surrogates — encoding to
    UTF-16 first is what makes those agree.
    """
    units = text.encode("utf-16-le")
    value = 0
    for index in range(0, len(units), 2):
        unit = units[index] | (units[index + 1] << 8)
        value = (value * 31 + unit) & 0xFFFFFFFF
    return value


def slot_dir_name(slot_id: str) -> str:
    """Directory name for one drill slot.

    The readable prefix keeps the folder greppable while the hash suffix keeps
    two phrases that sanitize to the same prefix apart.
    """
    readable = _NON_SLUG.sub("_", slot_id.lower()).strip("_")[:40]
    suffix = format(_java_string_hash(slot_id), "x")
    return f"slot_{suffix}" if not readable else f"{readable}_{suffix}"


def turn_file_name(transcript_index: int) -> str:
    """`turn_007.wav`. Kotlin pads the whole rendered string, so a negative index
    yields `turn_0-1.wav` rather than `turn_-01.wav` — kept, because the name is
    only ever an opaque key and diverging would strand clips written by the
    other app."""
    return f"turn_{str(transcript_index).rjust(3, '0')}.wav"


def session_dir_name(session_id: int) -> str:
    return f"session_{session_id}"


def clip_duration_ms(pcm_bytes: int) -> int:
    return (pcm_bytes // BYTES_PER_SAMPLE) * 1_000 // SAMPLE_RATE


def _write_wav(pcm: bytes, path: str) -> None:
    with wave.open(path, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(BYTES_PER_SAMPLE)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(pcm)


def _prepare(raw_pcm: bytes) -> bytes:
    bounded = raw_pcm[:MAX_TURN_BYTES] if len(raw_pcm) > MAX_TURN_BYTES else raw_pcm
    return trim_edge_silence(bounded)


def _save(pcm: bytes, directory: str, file_name: str) -> dict[str, Any] | None:
    os.makedirs(directory, exist_ok=True)
    output = os.path.join(directory, file_name)
    try:
        _write_wav(pcm, output)
    except OSError:
        # A half-written clip is worse than none: the index would point at a file
        # that plays as a click. Remove it and report nothing was saved.
        try:
            os.remove(output)
        except OSError:
            pass
        return None
    return {
        "relativePath": os.path.relpath(output, config.BASE_DIR).replace(os.sep, "/"),
        "durationMs": clip_duration_ms(len(pcm)),
    }


def save_turn(session_id: int, transcript_index: int, raw_pcm: bytes) -> dict[str, Any] | None:
    """Save one learner turn. Returns `None` when the turn was all silence."""
    pcm = _prepare(raw_pcm)
    if not pcm:
        return None
    return _save(
        pcm,
        os.path.join(audio_root(), session_dir_name(session_id)),
        turn_file_name(transcript_index),
    )


def save_drill_take(
    slot_id: str,
    raw_pcm: bytes,
    recorded_at: int | None = None,
) -> dict[str, Any] | None:
    """Save one short practice take belonging to a drill slot (Say It
    listen-and-repeat), rather than to a session turn.

    `recorded_at` names the file so takes of one phrase stay ordered on disk.
    """
    if not slot_id.strip():
        return None
    pcm = _prepare(raw_pcm)
    if not pcm:
        return None
    if recorded_at is None:
        recorded_at = int(time.time() * 1000)
    return _save(
        pcm,
        os.path.join(audio_root(), DRILL_DIR, slot_dir_name(slot_id)),
        f"take_{recorded_at}.wav",
    )


def resolve(relative_path: str) -> str | None:
    """Absolute path of a stored clip, or `None` if it escapes the clip root.

    Paths reach here from stored transcripts and setting blobs, which a learner
    can edit; the containment check is what stops `../../db/sessions.db` from
    being handed to a delete.
    """
    if not relative_path or not relative_path.strip():
        return None
    try:
        root = os.path.realpath(audio_root())
        candidate = os.path.realpath(os.path.join(config.BASE_DIR, relative_path))
        if not os.path.isfile(candidate):
            return None
        if not candidate.startswith(root + os.sep):
            return None
        return candidate
    except OSError:
        return None


def delete_clip(relative_path: str) -> None:
    """Delete one clip by its stored relative path (containment-checked)."""
    target = resolve(relative_path)
    if target is None:
        return
    try:
        os.remove(target)
    except OSError:
        pass


def audio_paths_in_transcript(raw_transcript: str) -> list[str]:
    """Clip paths referenced by a stored transcript blob.

    Split out from :func:`delete_audio_referenced_by` so the same reading can be
    tested, and reused, without deleting anything.
    """
    try:
        turns = json.loads(raw_transcript if raw_transcript.strip() else "[]")
    except (ValueError, TypeError):
        return []
    if not isinstance(turns, list):
        return []
    # A non-object element still contributes an entry. Android reads the array
    # positionally and lets a missing object fall through to the empty string,
    # which `resolve` then rejects; dropping the slot here instead would make the
    # returned list disagree with Kotlin's for the same transcript.
    paths: list[str] = []
    for turn in turns:
        value = turn.get(TRANSCRIPT_AUDIO_KEY) if isinstance(turn, dict) else None
        paths.append(value if isinstance(value, str) else "")
    return paths


def delete_audio_referenced_by(raw_transcript: str) -> None:
    """Delete every clip a session's transcript points at.

    Called when a session is deleted: the row goes, so its recordings must go
    with it rather than linger as orphaned audio of a learner's voice.
    """
    for path in audio_paths_in_transcript(raw_transcript):
        delete_clip(path)


def delete_session_audio(session_id: int) -> None:
    """Remove a session's whole clip directory.

    Android has no equivalent — it deletes strictly by transcript reference.
    Desktop needs this because a session that crashed before its transcript was
    written still left turn clips on disk, and nothing else would ever name them.
    """
    directory = os.path.join(audio_root(), session_dir_name(session_id))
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
