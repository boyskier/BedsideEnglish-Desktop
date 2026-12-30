"""Record a whole in-person role-play (Korean CPX peer mode, 친구와 역할극).

Desktop counterpart of Android `voice/PeerRecorder.kt`. It never streams: it
only captures the room through the app's usual microphone path
(`audio_io.AudioCapture`, i.e. `sounddevice`), and the recording is transcribed
afterwards.

Format. Android writes ADTS AAC (about 3 MB for 12 minutes) and sends it inline
as `audio/aac`. The desktop ships no AAC encoder, so the recording is 16-bit mono
PCM in a WAV container, sent as `audio/wav` — its real type. Uncompressed audio
is far larger, and Gemini caps an inline request near 20 MB, so `encode` picks
the highest sample rate whose WAV still fits: 16 kHz for a short station, 8 kHz
(telephone quality, still transcribable) for a full twelve minutes. Capture
stops by itself at `MAX_SECONDS`, the longest recording that fits at all.

Not thread-safe; drive it from one place (the screen). `on_chunk` runs on the
PortAudio thread and only appends bytes.
"""
from __future__ import annotations

import threading
from typing import Callable, Optional

from app.api.gemini_service import pcm16_to_wav_bytes
from app.voice.audio_io import AudioCapture, resample_pcm16, resolve_input_device, sounddevice_available
from app.voice.mic_level import pcm16_rms

CAPTURE_RATE = 16_000
BYTES_PER_SAMPLE = 2
MIME_TYPE = "audio/wav"
# Sample rates tried in order; the first whose WAV fits `MAX_INLINE_BYTES` is sent.
ENCODE_RATES = (16_000, 12_000, 8_000)
# Raw bytes that still leave room, once base64 adds a third, under the inline request cap.
MAX_INLINE_BYTES = 14_000_000
# Longest recording that fits at the lowest rate (about 14.5 minutes).
MAX_SECONDS = MAX_INLINE_BYTES // (ENCODE_RATES[-1] * BYTES_PER_SAMPLE)
# Below this nothing usable was captured (Android: a file of 1 kB or less).
MIN_SECONDS = 1.0


def encode(pcm: bytes, sample_rate: int = CAPTURE_RATE) -> tuple[bytes, str]:
    """`(wav_bytes, mime_type)` for a 16-bit mono recording, downsampled until it fits inline."""
    data = pcm[: len(pcm) - (len(pcm) % BYTES_PER_SAMPLE)]
    for rate in ENCODE_RATES:
        if rate > sample_rate:
            continue
        resampled = resample_pcm16(data, sample_rate, rate)
        if len(resampled) <= MAX_INLINE_BYTES:
            return pcm16_to_wav_bytes(resampled, rate), MIME_TYPE
    lowest = min(ENCODE_RATES[-1], sample_rate)
    resampled = resample_pcm16(data, sample_rate, lowest)[:MAX_INLINE_BYTES]
    return pcm16_to_wav_bytes(resampled, lowest), MIME_TYPE


class PeerRecorder:
    def __init__(self, on_limit: Optional[Callable[[], None]] = None) -> None:
        self._capture: Optional[AudioCapture] = None
        self._buffer = bytearray()
        self._lock = threading.Lock()
        self._limit_bytes = MAX_SECONDS * CAPTURE_RATE * BYTES_PER_SAMPLE
        self._limit_hit = False
        # Called once (PortAudio thread) when the recording reaches its size limit.
        self._on_limit = on_limit
        # Latest input level, for a "the microphone hears you" meter.
        self.level = 0.0

    @property
    def is_recording(self) -> bool:
        return self._capture is not None

    @property
    def limit_reached(self) -> bool:
        return self._limit_hit

    def start(self, device_label: str = "") -> None:
        """Open the microphone and start capturing. Raises when it cannot."""
        self.stop_quietly()
        if not sounddevice_available():
            raise RuntimeError("sounddevice가 설치되어 있지 않아 녹음할 수 없어요.")
        with self._lock:
            self._buffer = bytearray()
        self._limit_hit = False
        self.level = 0.0
        capture = AudioCapture(self._on_chunk, CAPTURE_RATE,
                               device=resolve_input_device(device_label))
        capture.start()
        self._capture = capture

    def _on_chunk(self, data: bytes) -> None:
        self.level = pcm16_rms(data) or 0.0
        notify = False
        with self._lock:
            room = self._limit_bytes - len(self._buffer)
            if room > 0:
                self._buffer.extend(data[:room])
            if len(self._buffer) >= self._limit_bytes and not self._limit_hit:
                self._limit_hit = True
                notify = True
        if notify and self._on_limit is not None:
            self._on_limit()

    def stop(self) -> Optional[tuple[bytes, str]]:
        """Stop and return `(audio_bytes, mime_type)`, or None when nothing usable was captured."""
        if self._capture is None:
            return None
        self.stop_quietly()
        with self._lock:
            pcm = bytes(self._buffer)
            self._buffer = bytearray()
        if len(pcm) < MIN_SECONDS * CAPTURE_RATE * BYTES_PER_SAMPLE:
            return None
        return encode(pcm)

    def stop_quietly(self) -> None:
        capture = self._capture
        self._capture = None
        if capture is not None:
            try:
                capture.stop()
            except Exception:
                pass
