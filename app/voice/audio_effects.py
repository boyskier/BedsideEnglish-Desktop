"""Deterministic listening-drill environment effects with safety limiting."""
from __future__ import annotations

import math
import hashlib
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
        spectrum = np.fft.rfft(samples)
        freqs = np.fft.rfftfreq(len(samples), 1.0 / sample_rate)
        spectrum[(freqs < 300.0) | (freqs > 3400.0)] = 0
        samples = np.fft.irfft(spectrum, n=len(samples)).astype(np.float32)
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
