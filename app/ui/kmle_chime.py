"""The short tone a timed station plays at its announcements.

Port of Android `ui/StationChime.kt`: one beep for "종료 2분 전", two for "시험
종료", standing in for the exam hall's automated announcements. Best effort — a
machine with no tone output just shows the on-screen banner.

The tone is produced on a daemon thread, never the Tk thread: `winsound.Beep`
blocks for the length of the tone, and so does opening an output device.
"""
from __future__ import annotations

import sys
import threading
import time

TONE_HZ = 880
TONE_MS = 250
GAP_SECONDS = 0.15


def _beep() -> None:
    if sys.platform.startswith("win"):
        import winsound

        winsound.Beep(TONE_HZ, TONE_MS)
        return
    # Elsewhere: a sine burst through the app's usual audio output library.
    import numpy as np
    import sounddevice as sd

    rate = 24_000
    t = np.arange(int(rate * TONE_MS / 1000)) / rate
    wave = (0.25 * np.sin(2 * np.pi * TONE_HZ * t) * 32767).astype(np.int16)
    sd.play(wave, samplerate=rate, blocking=True)


def _sound(double: bool) -> None:
    try:
        _beep()
        if double:
            time.sleep(GAP_SECONDS)
            _beep()
    except Exception:
        # No audio device, a missing library, a locked output — the banner still shows.
        pass


def play(double: bool) -> None:
    """Sound the station chime without blocking the caller."""
    threading.Thread(target=_sound, args=(double,), name="kmle-chime", daemon=True).start()
