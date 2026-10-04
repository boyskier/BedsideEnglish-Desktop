"""LOG-29a — the deterministic half of the live-audio contract.

Port of Android ``voice/VoiceSessionSafety.kt``.

Everything about a live session that must be *decidable* rather than observed
lives here: when the microphone is echo-suppressed, when a "Listening" status is
still current, and when the learner is told their mic is dead. The socket, the
device and the threads are LOG-29b–g; this is the part that can be tested
without any of them, which is why it is split out first.

Thread-safe by construction: the capture callback runs on the audio thread and
everything else on the Tk thread, so every method takes the lock.
"""
from __future__ import annotations

import array
import math
import threading
from typing import Callable

DEFAULT_ECHO_PREVENTION = True

#: How long after the model stops speaking the microphone stays suppressed.
#: The speaker is still physically emitting the last block when the buffer empties.
ECHO_TAIL_MILLIS = 250

#: How long a session runs before a silent microphone is worth mentioning.
MIC_WARNING_AFTER_MILLIS = 12_000

#: Peak RMS below which the input is treated as "nothing is reaching the app".
QUIET_MIC_RMS_THRESHOLD = 200.0

#: Reconnect policy. An unverified guess pending an on-device check against real
#: provider latency, kept in one place so it is a one-line tune.
RECONNECT_MAX_ATTEMPTS = 5
RECONNECT_BASE_DELAY_MILLIS = 1_000
RECONNECT_MAX_DELAY_MILLIS = 16_000

_NANOS_PER_MILLI = 1_000_000

#: Kotlin's `Long.MAX_VALUE` / `MIN_VALUE`, used as open-ended deadlines.
_FOREVER = 9_223_372_036_854_775_807
_NEVER = -9_223_372_036_854_775_808


def should_start_live_microphone(is_mock: bool, api_key: str) -> bool:
    """Typed demo/dev mock is a strict no-microphone path."""
    return not is_mock and bool((api_key or "").strip() or api_key)


class VoiceSessionSafety:
    """The live-session state machine, free of audio hardware.

    The recorder owns each non-silent input buffer. Echo suppression returns a
    cached immutable zero buffer of the same size, avoiding a fresh allocation
    for every microphone callback — and callers use *identity* to decide whether
    the real chunk belongs in pronunciation capture.
    """

    def __init__(
        self,
        now_nanos: Callable[[], int] | None = None,
        echo_tail_millis: int = ECHO_TAIL_MILLIS,
        mic_warning_after_millis: int = MIC_WARNING_AFTER_MILLIS,
        quiet_mic_threshold: float = QUIET_MIC_RMS_THRESHOLD,
    ) -> None:
        self._now_nanos = now_nanos or (lambda: int(_monotonic_nanos()))
        self._echo_tail_nanos = max(0, echo_tail_millis) * _NANOS_PER_MILLI
        self._mic_warning_after_nanos = max(0, mic_warning_after_millis) * _NANOS_PER_MILLI
        self._quiet_mic_threshold = quiet_mic_threshold
        self._lock = threading.RLock()

        self._running = False
        self._session_started_at_nanos = 0
        self._mic_peak_rms = 0.0
        self._mic_warning_delivered = False

        self._ai_audio_active = False
        self._echo_tail_until_nanos = _NEVER
        self._playback_state_version = 0
        self._cached_silence = b""

    # ── session lifetime ─────────────────────────────────────────────────────

    def start_session(self) -> None:
        with self._lock:
            self._running = True
            self._session_started_at_nanos = self._now_nanos()
            self._mic_peak_rms = 0.0
            self._mic_warning_delivered = False
            self._ai_audio_active = False
            self._echo_tail_until_nanos = _NEVER
            self._playback_state_version += 1

    def stop_session(self) -> None:
        with self._lock:
            self._running = False
            self._ai_audio_active = False
            self._echo_tail_until_nanos = _NEVER
            self._playback_state_version += 1

    # ── model turn boundaries ────────────────────────────────────────────────

    def mark_ai_audio_started(self) -> bool:
        """True only for the first audio chunk of a model turn."""
        with self._lock:
            if not self._running:
                return False
            is_new_turn = not self._ai_audio_active
            if is_new_turn:
                self._playback_state_version += 1
            self._ai_audio_active = True
            # While a turn is active, a finite tail deadline from the previous
            # turn is irrelevant.
            self._echo_tail_until_nanos = _FOREVER
            return is_new_turn

    def mark_ai_turn_complete(self) -> int:
        """A token with which a delayed "Listening" status can reject a stale turn."""
        with self._lock:
            return self._mark_ai_turn_complete_locked()

    def mark_ai_turn_complete_if_active(self) -> int | None:
        """Completes playback only when audio is still active, atomically."""
        with self._lock:
            if not self._running or not self._ai_audio_active:
                return None
            return self._mark_ai_turn_complete_locked()

    def _mark_ai_turn_complete_locked(self) -> int:
        if not self._running or not self._ai_audio_active:
            return self._playback_state_version
        self._ai_audio_active = False
        self._echo_tail_until_nanos = _saturating_add(
            self._now_nanos(), self._echo_tail_nanos)
        self._playback_state_version += 1
        return self._playback_state_version

    def mark_ai_audio_interrupted(self) -> int:
        """Barge-in stops output immediately, with no echo tail.

        The tail exists because the speaker is still emitting; a cancelled turn
        means it is not, and holding the mic shut would eat the interruption the
        learner just made.
        """
        with self._lock:
            if not self._running:
                return self._playback_state_version
            self._ai_audio_active = False
            self._echo_tail_until_nanos = _NEVER
            self._playback_state_version += 1
            return self._playback_state_version

    def can_announce_listening(self, turn_token: int) -> bool:
        with self._lock:
            return (self._running
                    and turn_token == self._playback_state_version
                    and not self._ai_audio_active
                    and self._now_nanos() >= self._echo_tail_until_nanos)

    # ── the microphone ───────────────────────────────────────────────────────

    def prepare_mic_chunk(
        self, chunk: bytes, echo_prevention: bool = DEFAULT_ECHO_PREVENTION
    ) -> bytes:
        """The exact bytes to send for this recorder callback.

        Returns the *same object* when live speech is allowed, so callers can use
        identity to decide whether the real chunk belongs in pronunciation
        capture — a substituted silence buffer must never be analysed as speech.
        """
        with self._lock:
            now = self._now_nanos()
            suppress = (self._running and echo_prevention
                        and (self._ai_audio_active or now < self._echo_tail_until_nanos))
            if suppress:
                return self._silence_of_size_locked(len(chunk))
            if self._running:
                self._update_mic_peak_locked(chunk)
            return chunk

    @staticmethod
    def emergency_mute(chunk: bytes) -> bytes:
        """Zeroes of the same length. Kotlin overwrites in place; bytes are
        immutable here, so the same size is what carries over."""
        return b"\x00" * len(chunk)

    def should_emit_mic_warning(self) -> bool:
        """Marks and returns the quiet-mic warning exactly once per session."""
        with self._lock:
            if not self._running or self._mic_warning_delivered:
                return False
            if self._now_nanos() - self._session_started_at_nanos < self._mic_warning_after_nanos:
                return False
            if self._mic_peak_rms >= self._quiet_mic_threshold:
                return False
            self._mic_warning_delivered = True
            return True

    def peak_mic_rms(self) -> float:
        with self._lock:
            return self._mic_peak_rms

    # ── internals ────────────────────────────────────────────────────────────

    def _silence_of_size_locked(self, size: int) -> bytes:
        if len(self._cached_silence) != size:
            self._cached_silence = b"\x00" * size
        return self._cached_silence

    def _update_mic_peak_locked(self, chunk: bytes) -> None:
        usable = len(chunk) - (len(chunk) % 2)
        if usable < 2:
            return
        samples = array.array("h")
        samples.frombytes(bytes(chunk[:usable]))
        if not samples:
            return
        rms = math.sqrt(sum(s * s for s in samples) / len(samples))
        if rms > self._mic_peak_rms:
            self._mic_peak_rms = rms


def _saturating_add(value: int, increment: int) -> int:
    if increment <= 0:
        return value
    return _FOREVER if value > _FOREVER - increment else value + increment


def _monotonic_nanos() -> int:
    import time

    return time.monotonic_ns()


__all__ = [
    "DEFAULT_ECHO_PREVENTION",
    "ECHO_TAIL_MILLIS",
    "MIC_WARNING_AFTER_MILLIS",
    "QUIET_MIC_RMS_THRESHOLD",
    "RECONNECT_BASE_DELAY_MILLIS",
    "RECONNECT_MAX_ATTEMPTS",
    "RECONNECT_MAX_DELAY_MILLIS",
    "VoiceSessionSafety",
    "should_start_live_microphone",
]
