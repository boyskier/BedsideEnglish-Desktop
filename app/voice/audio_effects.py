"""Deterministic listening-drill environment effects with safety limiting."""
from __future__ import annotations

import math
import hashlib
import struct
from typing import Any


NOISE_PROFILES = {
    "clean": {
        "label": "Clean studio",
        "target_snr_db": None,
        "description": "No added environment; use for clean replay and baseline scoring.",
    },
    "cafe": {
        "label": "Busy cafe",
        "target_snr_db": 15.0,
        "description": "Moderate broadband room noise with low conversational modulation.",
    },
    "transit": {
        "label": "Bus / station",
        "target_snr_db": 11.0,
        "description": "Stronger low-frequency vehicle hum plus broadband station noise.",
    },
    "hallway": {
        "label": "Echoing hallway",
        "target_snr_db": 20.0,
        "description": "Light delayed reflection and quiet room noise.",
    },
    "phone": {
        "label": "Phone call",
        "target_snr_db": 18.0,
        "description": "Telephone-band filtering with low background noise.",
    },
}


def _numpy():
    try:
        import numpy as np
        return np
    except Exception:
        return None


def _pcm_array(pcm: bytes, np):
    usable = pcm[: len(pcm) - (len(pcm) % 2)]
    return np.frombuffer(usable, dtype=np.int16).astype(np.float32)


def _rms(samples, np) -> float:
    if len(samples) == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples * samples)))


def apply_safety_limiter(samples, np, peak: float = 30000.0):
    if len(samples) == 0:
        return samples
    max_abs = float(np.max(np.abs(samples)))
    if max_abs > peak:
        samples = samples * (peak / max_abs)
    return np.clip(samples, -32768, 32767)


def apply_environment(
    pcm: bytes,
    sample_rate: int,
    profile: str = "clean",
    seed: int | str = 0,
) -> bytes:
    """Apply a reproducible environment profile to mono PCM16 audio.

    Effects are deliberately conservative and always pass through a hard peak
    limiter. If numpy is unavailable, clean audio is returned rather than
    risking a slow or unsafe fallback.
    """
    if not pcm or profile == "clean":
        return pcm
    if profile not in NOISE_PROFILES:
        profile = "clean"
    np = _numpy()
    if np is None or profile == "clean":
        return pcm

    samples = _pcm_array(pcm, np)
    if len(samples) == 0:
        return pcm
    # Python's built-in hash is randomized between processes, which would make
    # the same drill sound different after every app restart. Use a stable
    # digest so challenge metadata and validation ratings stay reproducible.
    seed_bytes = hashlib.sha256(str(seed).encode("utf-8")).digest()[:8]
    rng = np.random.default_rng(int.from_bytes(seed_bytes, "little"))

    if profile == "phone":
        # The band-limit is `telephone_bandlimit`'s RBJ biquad cascade, the same
        # filter Android runs (AudioEffects.applyEnvironment pre-filters with
        # telephoneBandlimit). This used to be an FFT brick wall applied here
        # while the biquad sat unused a few hundred lines below — two different
        # telephone filters in one file, and the listening lab got the one the
        # speaking judge does not use. A brick wall also rings: zeroing bins
        # outright is not what a phone line does to speech.
        samples = _pcm_array(telephone_bandlimit(pcm, sample_rate), np)
        if len(samples) == 0:
            return pcm
    elif profile == "hallway":
        delay = max(1, int(sample_rate * 0.075))
        reflected = np.zeros_like(samples)
        reflected[delay:] = samples[:-delay] * 0.24
        samples = samples + reflected

    signal_rms = max(_rms(samples, np), 1.0)
    noise = rng.normal(0.0, 1.0, len(samples)).astype(np.float32)

    if profile == "cafe":
        # Slowly changing envelope approximates nearby conversational activity.
        t = np.arange(len(samples), dtype=np.float32) / sample_rate
        noise *= 0.72 + 0.28 * np.sin(2 * np.pi * 3.7 * t) ** 2
    elif profile == "transit":
        t = np.arange(len(samples), dtype=np.float32) / sample_rate
        noise += 1.8 * np.sin(2 * np.pi * 78.0 * t)

    noise_rms = max(_rms(noise, np), 1e-6)
    snr_db = float(NOISE_PROFILES[profile]["target_snr_db"] or 60.0)
    target_noise_rms = signal_rms / (10 ** (snr_db / 20.0))
    samples = samples + noise * (target_noise_rms / noise_rms)
    samples = apply_safety_limiter(samples, np)
    return samples.astype(np.int16).tobytes()


def measure_pcm(pcm: bytes, sample_rate: int) -> dict[str, Any]:
    np = _numpy()
    if np is None or not pcm:
        return {
            "duration_seconds": len(pcm) / max(1, sample_rate * 2),
            "rms_dbfs": None,
            "peak_dbfs": None,
            "clipped_samples": None,
        }
    samples = _pcm_array(pcm, np)
    rms = _rms(samples, np)
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    return {
        "duration_seconds": len(samples) / max(1, sample_rate),
        "rms_dbfs": 20 * math.log10(max(rms, 1e-9) / 32768.0),
        "peak_dbfs": 20 * math.log10(max(peak, 1e-9) / 32768.0),
        "clipped_samples": int(np.sum(np.abs(samples) >= 32767)),
    }


def profile_metadata(profile: str) -> dict[str, Any]:
    return dict(NOISE_PROFILES.get(profile, NOISE_PROFILES["clean"]))


# ── telephone band-limiting ──────────────────────────────────────────────────
# Ported from Android `voice/AudioEffects.telephoneBandlimit` for ledger LOG-05,
# which is the only caller: the speaking judge's `strict` mode hands the blind
# listener the same narrow-band signal a phone order carries, so "would this
# survive a phone call?" is asked with a phone-shaped signal rather than as a
# stricter opinion about a clean one. The rest of `AudioEffects` stays LOG-29 —
# only the function that gates LOG-05 moved, as `_should_start_live_microphone`
# did for LOG-13 (ledger §4.5).

#: A 300–3400 Hz passband, the classic telephone channel.
TELEPHONE_HIGHPASS_HZ = 300.0
TELEPHONE_LOWPASS_HZ = 3400.0

#: Butterworth Q (1/sqrt(2)) — the flattest passband, so the filter shapes
#: bandwidth without colouring what is left.
_BIQUAD_Q = 0.70710678


def _biquad(samples: list[float], sample_rate: int, cutoff_hz: float, highpass: bool) -> None:
    """One RBJ biquad pass, in place.

    An IIR filter is sequential by construction — each output depends on the two
    before it — so this stays a plain loop rather than reaching for numpy, which
    could not vectorise it anyway and is an optional dependency here.
    """
    if not samples or sample_rate <= 0:
        return
    w0 = 2.0 * math.pi * (cutoff_hz / sample_rate)
    cos_w0 = math.cos(w0)
    sin_w0 = math.sin(w0)
    alpha = sin_w0 / (2.0 * _BIQUAD_Q)
    if highpass:
        b0 = (1.0 + cos_w0) / 2.0
        b1 = -(1.0 + cos_w0)
        b2 = (1.0 + cos_w0) / 2.0
    else:
        b0 = (1.0 - cos_w0) / 2.0
        b1 = 1.0 - cos_w0
        b2 = (1.0 - cos_w0) / 2.0
    a0 = 1.0 + alpha
    a1 = -2.0 * cos_w0
    a2 = 1.0 - alpha
    nb0, nb1, nb2 = b0 / a0, b1 / a0, b2 / a0
    na1, na2 = a1 / a0, a2 / a0
    x1 = x2 = y1 = y2 = 0.0
    for index in range(len(samples)):
        x0 = samples[index]
        y0 = nb0 * x0 + nb1 * x1 + nb2 * x2 - na1 * y1 - na2 * y2
        samples[index] = y0
        x2, x1 = x1, x0
        y2, y1 = y1, y0


def telephone_bandlimit(pcm: bytes, sample_rate: int) -> bytes:
    """Squeeze PCM16 mono into a telephone passband.

    Returns the input unchanged when there is nothing to filter (empty buffer,
    non-positive rate, or fewer than two bytes), matching Kotlin. The low-pass
    cutoff is held below Nyquist so a low sample rate cannot ask for a corner
    the signal cannot represent.
    """
    if not pcm or sample_rate <= 0:
        return pcm
    usable_len = len(pcm) - (len(pcm) % 2)
    if usable_len <= 0:
        return pcm
    samples = [float(v) for v in struct.unpack(f"<{usable_len // 2}h", pcm[:usable_len])]
    if not samples:
        return pcm
    _biquad(samples, sample_rate, TELEPHONE_HIGHPASS_HZ, highpass=True)
    _biquad(samples, sample_rate, min(TELEPHONE_LOWPASS_HZ, sample_rate / 2.0 - 100.0), highpass=False)
    limited = _limit_samples(samples)
    # Kotlin writes `v.toInt().toShort()`: a float-to-int conversion that
    # truncates toward zero, not Python's round-half-even.
    return struct.pack(f"<{len(limited)}h", *(int(v) for v in limited))


#: Peak a normalized attempt is lifted toward. Short of full scale on purpose —
#: a recording pushed to 32767 clips on the loud syllables the judge listens to.
SPEECH_TARGET_PEAK = 22_000.0

#: Ceiling on the lift. Beyond this the room is being amplified, not the voice.
MAX_SPEECH_GAIN = 12.0

#: Below this peak there is no voice to normalize, only noise to make louder.
MIN_NORMALIZABLE_PEAK = 200.0


def normalize_for_speech(pcm: bytes, sample_rate: int = 16_000) -> bytes:
    """Lift a quiet attempt to a level the judge can actually assess.

    Port of Kotlin `AudioEffects.normalizeForSpeech`. A built-in laptop mic held
    at speaking distance records several times quieter than a headset, and the
    blind listener hears the difference as mumbling rather than as gain. Without
    this the same sentence gets a worse verdict on worse hardware.

    Returns the input unchanged whenever normalizing would be wrong rather than
    merely unnecessary: nothing to work with, already loud enough, or a lift so
    small (≤1.05×) it is not worth reallocating the buffer for.
    """
    if sample_rate <= 0:
        return pcm
    usable_len = len(pcm) - (len(pcm) % 2)
    if usable_len < 2:
        return pcm
    samples = struct.unpack(f"<{usable_len // 2}h", pcm[:usable_len])
    peak = max(abs(sample) for sample in samples)
    if peak < MIN_NORMALIZABLE_PEAK or peak >= SPEECH_TARGET_PEAK:
        return pcm
    gain = min(MAX_SPEECH_GAIN, SPEECH_TARGET_PEAK / peak)
    if gain <= 1.05:
        return pcm
    # Kotlin's `(sample * gain).toInt()` truncates toward zero before clamping,
    # so rounding here would drift by a bit on half the samples.
    scaled = [max(-32_768, min(32_767, int(sample * gain))) for sample in samples]
    return struct.pack(f"<{len(scaled)}h", *scaled)


def _limit_samples(samples: list[float], peak: float = 30000.0) -> list[float]:
    """`AudioEffects.applySafetyLimiter` on a plain list.

    NaN/Inf are zeroed before the peak is measured — one poisoned sample would
    otherwise scale the whole buffer to silence — but the *scale* is applied to
    the original samples, exactly as Kotlin does.
    """
    if not samples:
        return []
    clean = [0.0 if (v != v or v in (float("inf"), float("-inf"))) else v for v in samples]
    max_abs = max((abs(v) for v in clean), default=0.0)
    scale = peak / max_abs if max_abs > peak else 1.0
    out = []
    for value in samples:
        scaled = value * scale
        if scaled < -32768.0:
            scaled = -32768.0
        elif scaled > 32767.0:
            scaled = 32767.0
        out.append(scaled)
    return out
