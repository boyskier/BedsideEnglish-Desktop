"""
Real-time microphone capture and speaker playback for the live voice backends.

PCM16, mono, little-endian throughout (the format both Gemini Live and OpenAI
Realtime expect/produce). Sample rates differ per backend and are supplied by
the caller (Gemini mic 16 kHz / speaker 24 kHz; OpenAI 24 kHz both ways).

Threading model
---------------
PortAudio runs its stream callbacks in a dedicated high-priority thread, so the
callbacks here do as little as possible and never touch the asyncio loop or
tkinter directly:

- ``AudioCapture`` hands each raw PCM chunk to a plain ``on_chunk(bytes)``
  callback. The owning session bridges that to the voice client's event loop via
  ``run_coroutine_threadsafe`` (see ``SessionBase._on_mic_chunk``).
- ``AudioPlayer`` keeps a thread-safe byte buffer that its output callback
  drains; ``play(bytes)`` simply appends (safe to call from any thread).

We use the ``Raw*`` stream variants so the dependency is just ``sounddevice``
(PortAudio) — no numpy required at runtime.
"""
from __future__ import annotations

import threading
from typing import Callable, Optional


def sounddevice_available() -> bool:
    """True if sounddevice (PortAudio) can be imported."""
    try:
        import sounddevice  # noqa: F401
    except Exception:
        return False
    return True


def resample_pcm16(data: bytes, from_rate: int, to_rate: int) -> bytes:
    if from_rate == to_rate or not data:
        return data
    try:
        import numpy as np
        samples = np.frombuffer(data, dtype=np.int16)
        num_samples = len(samples)
        if num_samples == 0:
            return data
        num_target_samples = int(num_samples * to_rate / from_rate)
        if num_target_samples <= 0:
            return b""
        src_indices = np.arange(num_samples)
        target_indices = np.linspace(0, num_samples - 1, num_target_samples)
        resampled = np.interp(target_indices, src_indices, samples)
        return resampled.astype(np.int16).tobytes()
    except Exception:
        import array
        samples_arr = array.array("h")
        samples_arr.frombytes(data[: len(data) - (len(data) % 2)])
        if not samples_arr:
            return data
        ratio = to_rate / from_rate
        out_len = int(len(samples_arr) * ratio)
        if out_len <= 0:
            return b""
        out_samples = array.array("h", [0] * out_len)
        for i in range(out_len):
            src_idx = min(int(i / ratio), len(samples_arr) - 1)
            out_samples[i] = samples_arr[src_idx]
        return out_samples.tobytes()


def _downmix_to_mono(data: bytes, channels: int) -> bytes:
    """Average interleaved PCM16 channels down to a single mono channel.

    Some inputs (notably WASAPI mic arrays) only open multi-channel; the live
    voice backends want mono, so we fold the channels together here."""
    if channels <= 1 or not data:
        return data
    try:
        import numpy as np
        samples = np.frombuffer(data, dtype=np.int16)
        usable = len(samples) - (len(samples) % channels)
        if usable <= 0:
            return data
        frames = samples[:usable].reshape(-1, channels)
        mono = frames.mean(axis=1).astype(np.int16)
        return mono.tobytes()
    except Exception:
        import array
        samples = array.array("h")
        samples.frombytes(data[: len(data) - (len(data) % 2)])
        usable = len(samples) - (len(samples) % channels)
        out = array.array("h", [0] * (usable // channels))
        for i in range(len(out)):
            base = i * channels
            out[i] = sum(samples[base:base + channels]) // channels
        return out.tobytes()


# PortAudio snapshots the device list at initialization, so devices that
# (dis)connect later — e.g. Bluetooth earbuds switching profiles — are
# invisible until re-init. Re-init is only safe with no open streams, so the
# capture/playback classes keep a count.
_active_streams = 0
_streams_lock = threading.Lock()


def _stream_opened() -> None:
    global _active_streams
    with _streams_lock:
        _active_streams += 1


def _stream_closed() -> None:
    global _active_streams
    with _streams_lock:
        _active_streams = max(0, _active_streams - 1)


def refresh_devices() -> None:
    """Re-scan the audio device list if no streams are open (best-effort)."""
    with _streams_lock:
        if _active_streams:
            return
    try:
        import sounddevice as sd
        sd._terminate()
        sd._initialize()
    except Exception:
        pass


def _device_label(device: dict, hostapis) -> str:
    return f"[{hostapis[device['hostapi']]['name']}] {device['name']}"


def list_input_devices() -> list[str]:
    """Labels for every input-capable device, qualified by host API.

    The same physical mic appears once per Windows audio path (MME,
    DirectSound, WASAPI, WDM-KS) and these are NOT equivalent — a mic can be
    dead through one path and fine through another — so each path must be
    individually selectable."""
    import sounddevice as sd
    apis = sd.query_hostapis()
    labels: list[str] = []
    for d in sd.query_devices():
        if d["max_input_channels"] > 0:
            label = _device_label(d, apis)
            if label not in labels:
                labels.append(label)
    return labels


def list_output_devices() -> list[str]:
    """Labels for every output-capable device, qualified by host API."""
    import sounddevice as sd
    apis = sd.query_hostapis()
    labels: list[str] = []
    for d in sd.query_devices():
        if d["max_output_channels"] > 0:
            label = _device_label(d, apis)
            if label not in labels:
                labels.append(label)
    return labels


def resolve_output_device(label: str) -> Optional[int]:
    """Map a saved output device label to an index; None = system default."""
    if not label:
        return None
    import sounddevice as sd
    apis = sd.query_hostapis()
    devices = sd.query_devices()
    for i, d in enumerate(devices):
        if d["max_output_channels"] > 0 and _device_label(d, apis) == label:
            return i
    for i, d in enumerate(devices):
        if d["max_output_channels"] > 0 and d["name"] == label:
            return i
    return None


def resolve_input_device(label: str) -> Optional[int]:
    """Map a saved device label back to a device index; None = system default.

    Labels are stored (not indices) because indices shift as devices come and
    go; an unplugged device silently falls back to the default. Bare names
    saved by older versions still match via the fallback."""
    if not label:
        return None
    import sounddevice as sd
    apis = sd.query_hostapis()
    devices = sd.query_devices()
    for i, d in enumerate(devices):
        if d["max_input_channels"] > 0 and _device_label(d, apis) == label:
            return i
    for i, d in enumerate(devices):  # legacy: bare device name
        if d["max_input_channels"] > 0 and d["name"] == label:
            return i
    return None


class AudioCapture:
    """Streams microphone audio as raw PCM16 mono byte chunks."""

    def __init__(self, on_chunk: Callable[[bytes], None], sample_rate: int,
                 blocksize: int = 0, device: Optional[int] = None):
        self._on_chunk = on_chunk
        self._sample_rate = sample_rate
        # 0 → ~100 ms blocks, a good latency/overhead trade-off.
        self._blocksize = blocksize or (sample_rate // 10)
        self._device = device
        self._stream = None
        self._last_cb = 0.0

        # Resolve a (sample_rate, channels) combo the device actually accepts.
        # We want 16 kHz mono, but some devices reject it: WASAPI mics commonly
        # only open at their 48 kHz default, and report 2 input channels with no
        # mono mode. We probe, fall back to the device's native rate, and capture
        # at its real channel count — the callback downmixes to mono for us.
        self._stream_sample_rate = sample_rate
        self._channels = 1
        try:
            import sounddevice as sd
            sd.check_input_settings(device=device, samplerate=sample_rate, channels=1, dtype='int16')
        except Exception:
            try:
                import sounddevice as sd
                if device is None:
                    device_info = sd.query_devices(kind='input')
                else:
                    device_info = sd.query_devices(device, 'input')
                self._stream_sample_rate = int(device_info['default_samplerate'])
                # If the device has no mono mode, capture all its channels and
                # downmix; clamp to 2 so we never over-allocate exotic counts.
                max_in = int(device_info.get('max_input_channels', 1) or 1)
                try:
                    sd.check_input_settings(device=device, samplerate=self._stream_sample_rate,
                                            channels=1, dtype='int16')
                except Exception:
                    self._channels = max(1, min(max_in, 2))
            except Exception:
                pass

    def start(self) -> None:
        import time as _time
        self._last_cb = _time.monotonic()
        self._open_stream()

    def _open_stream(self) -> None:
        import sounddevice as sd
        import time as _time

        channels = self._channels

        def callback(indata, frames, time_info, status):  # PortAudio thread
            self._last_cb = _time.monotonic()
            # Copy out of the transient CFFI buffer before it is reused.
            data = bytes(indata)
            if channels > 1:
                data = _downmix_to_mono(data, channels)
            if self._stream_sample_rate != self._sample_rate:
                data = resample_pcm16(data, self._stream_sample_rate, self._sample_rate)
            self._on_chunk(data)

        # Scale blocksize to match target duration at stream sample rate
        stream_blocksize = int(self._blocksize * self._stream_sample_rate / self._sample_rate)

        def _open(device, ch):
            stream = sd.RawInputStream(
                samplerate=self._stream_sample_rate,
                channels=ch,
                dtype="int16",
                blocksize=stream_blocksize,
                device=device,
                callback=callback,
            )
            stream.start()
            return stream

        try:
            self._stream = _open(self._device, channels)
        except Exception:
            # A specific device that won't open (gone, exclusive-held, or a
            # stale virtual device) shouldn't kill capture — fall back to the
            # system default mic so the user still gets audio.
            if self._device is None:
                raise
            self._device = None
            self._stream = _open(None, channels)
        self._last_cb = _time.monotonic()
        _stream_opened()

    def ensure_alive(self) -> None:
        """Restart the input stream if it silently stopped firing callbacks.

        1.5 s threshold (was 0.5 s): Realtek/Intel SST WASAPI drivers need a
        moment to fully release the device before we can reopen it; too-rapid
        restarts cause an immediate re-death loop that looks like 'briefly
        recognises then goes silent'."""
        import time as _time
        if _time.monotonic() - self._last_cb < 1.5:
            return

        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            _stream_closed()
            self._stream = None

        self._last_cb = _time.monotonic()
        try:
            self._open_stream()
        except Exception:
            pass

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
            _stream_closed()


class AudioPlayer:
    """Plays raw PCM16 mono audio fed incrementally via ``play()``."""

    _BYTES_PER_FRAME = 2  # int16 mono
    _SPEED_PREBUFFER_MS = 80

    def __init__(self, sample_rate: int, device: Optional[int] = None):
        self._sample_rate = sample_rate
        self._device = device
        self._buffer = bytearray()
        self._lock = threading.Lock()
        self._stream = None
        self._last_cb = 0.0  # monotonic time of the last output callback
        # Optional pitch-preserving speed control. Created lazily on the first
        # set_speed() call; only used from the thread that calls play() (the
        # tkinter main thread), so it needs no locking of its own.
        self._stretcher = None
        self._speed = 1.0
        self._speed_prebuffer = bytearray()
        self._speed_turn_started = False

        # Determine active stream sample rate (WASAPI shared mode fallback)
        self._stream_sample_rate = sample_rate
        try:
            import sounddevice as sd
            sd.check_output_settings(device=device, samplerate=sample_rate, channels=1, dtype='int16')
        except Exception:
            try:
                import sounddevice as sd
                if device is None:
                    device_info = sd.query_devices(kind='output')
                else:
                    device_info = sd.query_devices(device, 'output')
                self._stream_sample_rate = int(device_info['default_samplerate'])
            except Exception:
                pass

    def start(self) -> None:
        self._open_stream()

    def _open_stream(self) -> None:
        import sounddevice as sd
        import time as _time

        def callback(outdata, frames, time_info, status):  # PortAudio thread
            self._last_cb = _time.monotonic()
            needed = frames * self._BYTES_PER_FRAME
            with self._lock:
                n = min(needed, len(self._buffer))
                chunk = bytes(self._buffer[:n])
                del self._buffer[:n]
            if n < needed:
                # Underrun: pad with silence so playback stays glitch-free.
                chunk += b"\x00" * (needed - n)
            outdata[:] = chunk

        self._stream = sd.RawOutputStream(
            samplerate=self._stream_sample_rate,
            channels=1,
            dtype="int16",
            device=self._device,
            callback=callback,
        )
        self._stream.start()
        self._last_cb = _time.monotonic()
        _stream_opened()

    def ensure_alive(self) -> None:
        """Restart the output stream if it silently stopped consuming.

        Some Windows audio drivers (seen with Realtek + Intel SST) kill an
        idle stream after a few seconds without raising any error; the
        callback just stops firing. A healthy callback runs every few ms
        (emitting silence when the buffer is empty), so a stale timestamp
        means the stream is dead — reopen it and playback resumes from the
        buffered audio. 1.5 s threshold gives the driver time to release
        the device before we reopen (was 0.5 s, too-rapid restarts caused
        an immediate re-death loop on WASAPI shared mode)."""
        import time as _time
        if _time.monotonic() - self._last_cb < 1.5:
            return
            
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            _stream_closed()
            self._stream = None
            
        self._last_cb = _time.monotonic()
        try:
            self._open_stream()
        except Exception:
            pass  # device gone; next ensure_alive/play retries

    def set_speed(self, speed: float) -> None:
        """Set the playback speed multiplier (pitch-preserving; 1.0 = normal).

        Applies to audio queued via play() from now on, so it works live
        mid-session. Must be called from the same thread as play()."""
        try:
            speed = float(speed)
        except (TypeError, ValueError):
            return
        self._speed = speed
        if self._stretcher is None and abs(speed - 1.0) >= 1e-3:
            from app.voice.speed_control import StreamingTimeStretcher
            self._stretcher = StreamingTimeStretcher(self._sample_rate)
        if self._stretcher is not None:
            self._stretcher.set_speed(speed)

    def play(self, data: bytes) -> None:
        """Queue PCM bytes for playback. Safe to call from any thread."""
        if not data:
            return
        if self._stretcher is not None:
            try:
                data = self._stretcher.process(data)
            except Exception:
                pass  # never let DSP break playback — fall through unstretched
            if not data:
                return
            # Hold only a tiny amount at the start of a stretched turn. This
            # smooths irregular network chunks without waiting for generation
            # of the complete model response.
            if abs(self._speed - 1.0) >= 1e-3 and not self._speed_turn_started:
                self._speed_prebuffer.extend(data)
                target = (
                    self._sample_rate * self._BYTES_PER_FRAME
                    * self._SPEED_PREBUFFER_MS // 1000
                )
                if len(self._speed_prebuffer) < target:
                    return
                data = bytes(self._speed_prebuffer)
                self._speed_prebuffer.clear()
                self._speed_turn_started = True
        self._queue_output_bytes(data)

    def finish_turn(self) -> None:
        """Flush streaming time-stretch state at a model-turn boundary."""
        if self._stretcher is None:
            return
        try:
            tail = self._stretcher.finish()
        except Exception:
            self._stretcher.reset()
            tail = b""
        if self._speed_prebuffer:
            tail = bytes(self._speed_prebuffer) + tail
            self._speed_prebuffer.clear()
        self._speed_turn_started = False
        if tail:
            self._queue_output_bytes(tail)

    def play_complete(self, data: bytes, speed: float = 1.0) -> None:
        """Queue one complete utterance with a fully flushed time stretch.

        Live chunk processing intentionally retains a small WSOLA lookahead.
        A buffered Gemini turn has a known end, so use a fresh complete-PCM
        stretch to preserve the final phonemes and avoid joining two turns'
        overlap state.
        """
        if not data:
            return
        try:
            speed = float(speed)
        except (TypeError, ValueError):
            speed = 1.0
        if abs(speed - 1.0) >= 1e-3:
            try:
                from app.voice.speed_control import stretch_complete_pcm
                data = stretch_complete_pcm(data, self._sample_rate, speed)
            except Exception:
                pass
        if self._stretcher is not None:
            self._stretcher.reset()
        self._speed_prebuffer.clear()
        self._speed_turn_started = False
        self._queue_output_bytes(data)

    def _queue_output_bytes(self, data: bytes) -> None:
        """Resample and append already speed-adjusted PCM to the output buffer."""
        if self._stream_sample_rate != self._sample_rate:
            data = resample_pcm16(data, self._sample_rate, self._stream_sample_rate)
        with self._lock:
            self._buffer.extend(data)
        self.ensure_alive()

    def clear(self) -> None:
        """Drop any buffered audio (e.g. on barge-in / stop)."""
        with self._lock:
            self._buffer.clear()
        if self._stretcher is not None:
            self._stretcher.reset()
        self._speed_prebuffer.clear()
        self._speed_turn_started = False

    @property
    def buffered_bytes(self) -> int:
        with self._lock:
            return len(self._buffer)

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
            _stream_closed()
        self.clear()
