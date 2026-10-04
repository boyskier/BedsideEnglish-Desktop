"""LOG-30 — push-to-talk capture for a single spoken attempt.

Port of Android `voice/AttemptRecorder.kt` and `playAttemptPcm`. `voice/MicLevel.kt`
now lives in :mod:`app.voice.mic_level`, shared with the live-session meter.

Used by Say It takes, pronunciation practice, and the SRS speaking review: the
learner presses record, says one sentence, and hears it back. It wraps its own
capture stream so it can never disturb a live session's microphone path, and
produces 16 kHz PCM16 mono capped at :data:`MAX_SECONDS` — the same shape the
learner audio store and the analyzers expect.
"""
from __future__ import annotations

import threading
from typing import Callable, Optional

from app.voice.audio_io import AudioCapture, AudioPlayer
from app.voice.mic_level import MIC_LEVEL_FULL_SCALE, pcm16_mic_level

SAMPLE_RATE = 16_000
MAX_SECONDS = 45
MAX_BYTES = SAMPLE_RATE * 2 * MAX_SECONDS

# The meter reading lives in app/voice/mic_level.py — the live session meter
# reads it too, and one shared calibration is the whole point of that module
# (ledger LOG-29b). Re-exported here so existing callers keep working.


class AttemptRecorder:
    """Short single-attempt microphone recorder.

    Capture runs on PortAudio's thread, so the buffer is guarded by a lock and
    the recorder never touches tkinter itself — callers marshal `on_level` onto
    the UI thread the same way session code does.
    """

    def __init__(self, device: Optional[int] = None) -> None:
        self._device = device
        self._capture: AudioCapture | None = None
        self._buffer = bytearray()
        self._lock = threading.Lock()
        self._recording = False

    @property
    def is_recording(self) -> bool:
        return self._recording

    def start(
        self,
        on_level: Optional[Callable[[float], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> bool:
        """Begin capturing. Returns False if the microphone could not start."""
        if self._recording:
            return False
        with self._lock:
            self._buffer.clear()

        def on_chunk(chunk: bytes) -> None:
            with self._lock:
                remaining = MAX_BYTES - len(self._buffer)
                if remaining > 0:
                    self._buffer.extend(chunk[:remaining])
            if on_level is not None:
                # A meter must never be able to kill the recording it is
                # metering, so its failures are swallowed here.
                try:
                    on_level(pcm16_mic_level(chunk))
                except Exception:
                    pass

        try:
            self._capture = AudioCapture(on_chunk, SAMPLE_RATE, device=self._device)
            self._capture.start()
        except Exception as exc:
            self._capture = None
            self._recording = False
            if on_error is not None:
                on_error(str(exc))
            return False
        self._recording = True
        return True

    def _stop_capture(self) -> None:
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass
            self._capture = None
        self._recording = False

    def stop(self) -> bytes:
        """Stop capturing and return the recorded PCM (possibly empty)."""
        self._stop_capture()
        with self._lock:
            pcm = bytes(self._buffer)
            self._buffer.clear()
        return pcm

    def cancel(self) -> None:
        """Stop capturing and discard whatever was recorded."""
        self._stop_capture()
        with self._lock:
            self._buffer.clear()


def play_attempt_pcm(
    pcm: bytes,
    sample_rate: int = SAMPLE_RATE,
    on_complete: Optional[Callable[[], None]] = None,
) -> Optional[AudioPlayer]:
    """One-shot playback of a recorded attempt.

    Returns the player so the caller can stop it, or None on failure. A separate
    player from the session's: that one is fixed at the provider's 24 kHz
    playback rate and cannot be reused at the recorder's rate.
    """
    if len(pcm) < 2:
        return None
    try:
        player = AudioPlayer(sample_rate)
        player.start()
        player.play_complete(pcm)
    except Exception:
        return None

    if on_complete is not None:
        # Poll the player's own buffer rather than sleeping for the clip's
        # nominal length: the two drift apart when the device resamples.
        def watch() -> None:
            while True:
                try:
                    if player.buffered_bytes <= 0:  # a property, not a method
                        break
                except Exception:
                    break
                threading.Event().wait(0.05)
            try:
                on_complete()
            except Exception:
                pass

        threading.Thread(target=watch, daemon=True).start()
    return player
