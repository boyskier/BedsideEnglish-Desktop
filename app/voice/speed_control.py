"""
Pitch-preserving playback speed control for the AI's voice.

Listening to real-world English means coping with speakers far faster (or
slower) than the studio-clear pace the live models produce. Prompting the model
to "speak fast" is coarse and unreliable, so we also change speed client-side:
every audio chunk the model sends can be time-stretched before it reaches the
speaker, giving the learner a continuous 0.5×–2.5× dial that works mid-session
regardless of what the model does.

Algorithm: streaming WSOLA (Waveform Similarity Overlap-Add). Output is built
from ~30 ms input frames crossfaded at 50 % overlap; each next frame is taken
from the input at ``speed × output_hop`` and nudged within a ±7.5 ms tolerance
to the offset that best matches the previous frame's tail, which preserves
pitch and avoids the "chipmunk" artifact of plain resampling. Requires numpy
(already a hard dependency via matplotlib); without numpy we fall back to
plain resampling, which changes pitch but still changes speed.

Threading: not thread-safe by design. ``process``/``set_speed``/``reset`` are
all called from the tkinter main thread (audio_out events arrive via the UI
queue), so no locking is needed here.
"""
from __future__ import annotations

import math
import struct


def _numpy():
    try:
        import numpy as np
        return np
    except Exception:
        return None


#: Amplitude at or below which a flushed sample counts as the padding
#: :meth:`StreamingTimeStretcher.finish` fed itself rather than audio the model
#: produced. Must stay identical to WsolaStretcher.FINISH_SILENCE_FLOOR.
FINISH_SILENCE_FLOOR = 8


def trim_flush_padding(pcm: bytes, rate: int) -> bytes:
    """Drop the synthetic silence a flush fed itself, keeping a short tail.

    The padding is an input, not audio the model produced. Returning it means
    every AI turn at a non-unity speed ends with up to an eighth of a second of
    dead air before the microphone reopens -- which a learner reads as the app
    being slow to listen, and which is longest exactly where it is least wanted
    (the slower the speed, the further the padding stretches).

    Ledger LOG-38: Android returned it untrimmed until this was ported across.
    """
    if not pcm:
        return b""
    np = _numpy()
    if np is None:
        return pcm
    samples = np.frombuffer(pcm, dtype=np.int16)
    # int32 before abs: numpy's int16 abs(-32768) wraps back to -32768, so the
    # loudest sample a 16-bit stream can carry would be classified as silence and
    # a clipped final frame would be trimmed away entirely (ledger LOG-38, caught
    # by the vector once Kotlin's own trim landed).
    active = np.flatnonzero(np.abs(samples.astype(np.int32)) > FINISH_SILENCE_FLOOR)
    if not len(active):
        # Nothing above the floor at all: the flush produced no speech, so it is
        # all padding. Returning it would be dead air with nothing in front of it.
        return b""
    # ~10 ms of tail, so the last speech frame is not clipped mid-decay.
    end = min(len(samples), int(active[-1]) + max(1, rate // 100))
    return samples[:end].tobytes()


class StreamingTimeStretcher:
    """Incrementally time-stretch a PCM16 mono stream by a live-adjustable factor.

    speed > 1.0 → faster/shorter output; speed < 1.0 → slower/longer output.
    Holds at most ~40 ms of lookahead internally, so latency is inaudible.
    """

    MIN_SPEED = 0.5
    MAX_SPEED = 2.5

    def __init__(self, sample_rate: int):
        if sample_rate <= 0:
            # Without this, `max(32, int(0 * 0.015))` silently yields a 32-sample
            # hop and the stretcher runs on a geometry unrelated to the stream.
            raise ValueError(f"Invalid audio sample rate: {sample_rate}")
        self._rate = sample_rate
        self._speed = 1.0
        # 50 % overlap WSOLA geometry: 15 ms overlap/hop, 30 ms frames,
        # ±7.5 ms waveform-similarity search tolerance. Below 8 kHz those
        # millisecond figures round down to a hop of a handful of samples, so
        # the geometry is scaled finer instead (matching WsolaStretcher.kt).
        if sample_rate < 8_000:
            self._hop = max(8, int(sample_rate * 0.005))
            self._tol = max(4, int(sample_rate * 0.0025))
        else:
            self._hop = max(32, int(sample_rate * 0.015))
            self._tol = max(16, int(sample_rate * 0.0075))
        self._frame = 2 * self._hop
        self._reset_state()

    def _reset_state(self) -> None:
        np = _numpy()
        self._in = np.zeros(0, dtype=np.float32) if np is not None else b""
        self._tail = None      # previous frame's second half (length _hop)
        self._pos = 0.0        # analysis read position within self._in

    # ── public API ─────────────────────────────────────────────────────────────

    @property
    def speed(self) -> float:
        return self._speed

    def set_speed(self, speed: float) -> None:
        try:
            speed = float(speed)
        except (TypeError, ValueError):
            return
        if speed != speed:  # NaN would survive both clamps and poison `pos`
            return
        clamped = min(self.MAX_SPEED, max(self.MIN_SPEED, speed))
        # Snapped to 0.01 like WsolaStretcher.setSpeed. The analysis position
        # advances by `hop * speed` every synthesis hop, so an unsnapped speed
        # walks away from the other app's over the length of a turn.
        #
        # Two details are load-bearing. `floor(x + 0.5)` rather than round(),
        # because Python rounds halves to even and Java's Math.round does not.
        # And the multiply happens in float32, because Kotlin's does: a value
        # whose product lands exactly on a half in one width and just below it
        # in the other would otherwise snap to different hundredths.
        scaled = struct.unpack("f", struct.pack("f", clamped * 100.0))[0]
        self._speed = math.floor(scaled + 0.5) / 100.0

    def reset(self) -> None:
        """Drop all internal state (call on barge-in/turn flush/stream stop)."""
        self._reset_state()

    def finish(self) -> bytes:
        """Flush the WSOLA lookahead and reset state at a speech boundary."""
        if abs(self._speed - 1.0) < 1e-3:
            return self._drain_passthrough()
        np = _numpy()
        if np is None:
            self._reset_state()
            return b""

        # Future silence lets WSOLA emit the final speech frame. Trim that
        # synthetic padding so separate model turns never share overlap state.
        out = self.process(b"\x00\x00" * max(1, self._rate // 8))
        self._reset_state()
        if not out:
            return b""
        samples = np.frombuffer(out, dtype=np.int16)
        active = np.flatnonzero(np.abs(samples) > 8)
        if not len(active):
            return b""
        end = min(len(samples), int(active[-1]) + max(1, self._rate // 100))
        return samples[:end].tobytes()

    def process(self, data: bytes) -> bytes:
        """Feed raw PCM16 bytes in; get speed-adjusted PCM16 bytes out.

        Output length ≈ input length / speed (a sub-40 ms remainder stays
        buffered until the next chunk arrives — inaudible between chunks of a
        continuous stream).
        """
        if not data:
            return b""
        if abs(self._speed - 1.0) < 1e-3:
            # Unity speed: emit whatever is still buffered, then pass through.
            leftover = self._drain_passthrough()
            return leftover + data

        np = _numpy()
        if np is None:
            return self._resample_fallback(data)

        samples = np.frombuffer(data, dtype=np.int16).astype(np.float32)
        self._in = np.concatenate([self._in, samples])
        return self._run_wsola(np)

    # ── internals ──────────────────────────────────────────────────────────────

    def _drain_passthrough(self) -> bytes:
        """Emit buffered input verbatim and clear state (used at unity speed)."""
        np = _numpy()
        out = b""
        if np is not None and getattr(self, "_in", None) is not None and len(self._in):
            start = int(self._pos)
            if 0 <= start < len(self._in):
                out = self._in[start:].astype(np.int16).tobytes()
        self._reset_state()
        return out

    def _run_wsola(self, np) -> bytes:
        hop, frame, tol = self._hop, self._frame, self._tol
        out_chunks = []

        # Half-cosine crossfade ramps (equal-gain at the midpoint).
        if not hasattr(self, "_fade_up") or len(self._fade_up) != hop:
            ramp = np.linspace(0.0, np.pi, hop, dtype=np.float32)
            self._fade_up = (0.5 - 0.5 * np.cos(ramp)).astype(np.float32)
            self._fade_down = (1.0 - self._fade_up).astype(np.float32)

        while True:
            base = int(round(self._pos))
            if self._tail is None:
                # First frame: no similarity search yet.
                if base + frame > len(self._in):
                    break
                seg = self._in[base:base + frame]
                out_chunks.append(seg[:hop])
                self._tail = seg[hop:].copy()
                self._pos += hop * self._speed
                continue

            lo = base - tol
            hi = base + frame + tol
            if lo < 0:
                # Not enough left-context for the search yet; shrink tolerance.
                lo = 0
            if hi > len(self._in):
                break  # wait for more input

            # Find the offset whose start best continues the previous tail.
            # `search_len` goes negative once `lo` has been clamped to 0 with a
            # small `base`; there is no offset to search then, and letting the
            # window get shorter than the tail makes np.correlate silently swap
            # its arguments and return a best offset for the wrong question.
            search_len = hi - lo - frame
            if search_len < 0:
                best = 0
            else:
                window = self._in[lo:lo + len(self._tail) + search_len]
                # float64 to match Kotlin's Double accumulator: at hop-length
                # sums of products of ~1e4 magnitudes, a float32 accumulator
                # loses enough to pick a different offset on near-ties.
                corr = np.correlate(
                    window.astype(np.float64), self._tail.astype(np.float64),
                    mode="valid")
                best = int(np.argmax(corr)) if len(corr) else 0
            start = lo + best
            seg = self._in[start:start + frame]
            if len(seg) < frame:
                break

            out_chunks.append(self._tail * self._fade_down + seg[:hop] * self._fade_up)
            self._tail = seg[hop:].copy()
            self._pos += hop * self._speed

        # Trim consumed input so the buffer stays a few frames long.
        keep_from = int(self._pos) - tol
        if keep_from > 0:
            keep_from = min(keep_from, len(self._in))
            self._in = self._in[keep_from:]
            self._pos -= keep_from

        if not out_chunks:
            return b""
        out = np.concatenate(out_chunks)
        return np.clip(out, -32768, 32767).astype(np.int16).tobytes()

    def _resample_fallback(self, data: bytes) -> bytes:
        """No numpy: naive rate-change (pitch shifts, but speed still works)."""
        from app.voice.audio_io import resample_pcm16
        return resample_pcm16(data, int(self._rate * self._speed), self._rate)


def stretch_complete_pcm(data: bytes, sample_rate: int, speed: float) -> bytes:
    """Pitch-preserving stretch for a complete in-memory utterance.

    Streaming WSOLA normally retains a small lookahead tail. Padding and then
    trimming silence flushes that tail for replayable listening-lab clips.
    """
    if not data or abs(float(speed) - 1.0) < 1e-3:
        return data
    stretcher = StreamingTimeStretcher(sample_rate)
    stretcher.set_speed(speed)
    out = bytearray()
    chunk_bytes = max(2, (sample_rate // 10) * 2)
    for i in range(0, len(data), chunk_bytes):
        out.extend(stretcher.process(data[i:i + chunk_bytes]))
    out.extend(stretcher.finish())
    return bytes(out)
