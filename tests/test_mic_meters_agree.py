"""LOG-36 — every microphone meter answers the same question the same way.

The app shows a learner three different mic meters: the first-run audio
preflight, Preferences' "Test Mic", and the live session bar. All three answer
one question — "is the app hearing me right now?" — and they disagreed.

The preflight bar was linear and full at RMS 3000; the other two stepped through
a ladder; the recorder and session meters used the sqrt curve full at 6000. So a
learner could fill the preflight bar, conclude their mic was fine, and then watch
the same voice half-fill the meter in a real session. Neither reading raises,
and one of them is teaching the wrong thing.

None of this is Android drift — Android has no preflight meter widget at all.
It is the failure `voice/MicLevel.kt` exists as its own file to prevent, found
on the desktop while unifying it (ledger LOG-29b).
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from app.ui import widgets
from app.voice.mic_level import (
    MIC_LEVEL_FULL_SCALE,
    mic_level_from_rms,
    pcm16_mic_level,
    pcm16_rms,
)
from app.voice.session_safety import QUIET_MIC_RMS_THRESHOLD

UI_DIR = pathlib.Path(__file__).resolve().parent.parent / "app" / "ui"


def _tone(amplitude: int, samples: int = 320) -> bytes:
    return b"".join(
        (amplitude if index % 2 == 0 else -amplitude).to_bytes(2, "little", signed=True)
        for index in range(samples)
    )


def test_there_is_one_rms_implementation_left_in_the_ui():
    """Three copies of the same loop is three places to tune independently."""
    offenders = []
    for path in UI_DIR.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "sum(s * s for s in samples)" in text or "sum(sample * sample" in text:
            offenders.append(path.name)
    assert offenders == [], (
        f"hand-rolled RMS loops back in the UI: {offenders}. "
        "Use app.voice.mic_level.pcm16_rms."
    )


def test_the_curve_is_shared_not_reimplemented():
    """`mic_level_from_rms` and `pcm16_mic_level` cannot drift apart."""
    for amplitude in (0, 60, 375, 1500, 3000, 6000, 24000):
        chunk = _tone(amplitude)
        assert pcm16_mic_level(chunk) == pytest.approx(
            mic_level_from_rms(pcm16_rms(chunk))
        )


def test_every_meter_reads_the_same_chunk_the_same_way():
    """The preflight progressbar and the session bar move together.

    A percentage and a block character are different renderings, but they must
    be monotonic in each other: louder can never mean fewer blocks but a
    shorter bar, or vice versa.
    """
    readings = []
    for amplitude in (0, 60, 120, 250, 500, 1000, 2000, 4000, 8000):
        rms = pcm16_rms(_tone(amplitude))
        percent = mic_level_from_rms(rms) * 100.0
        blocks = widgets.MIC_BARS.index(widgets.mic_level_bar(rms))
        readings.append((rms, percent, blocks))

    for (_, prev_percent, prev_blocks), (_, percent, blocks) in zip(readings, readings[1:]):
        assert percent >= prev_percent
        assert blocks >= prev_blocks


def test_quiet_means_the_same_number_everywhere():
    """"We barely heard you", "the mic seems dead", and the ladder's third step
    are one judgement, so they are one constant."""
    from app.ui.coach import _AudioPreflightDialog

    assert _AudioPreflightDialog._OK_PEAK == QUIET_MIC_RMS_THRESHOLD
    assert widgets.MIC_BAR_THRESHOLDS[2] == QUIET_MIC_RMS_THRESHOLD

    text = (UI_DIR / "session_base.py").read_text(encoding="utf-8")
    assert "self._mic_peak < 200" not in text, \
        "the dead-mic warning went back to a bare literal"


def test_the_two_bar_ladders_are_one_object():
    """Identical copies are the dangerous kind: one gets tuned, one does not."""
    from app.ui.preferences_window import PreferencesWindow
    from app.ui.session_base import SessionBase

    assert SessionBase._LEVEL_THRESHOLDS is widgets.MIC_BAR_THRESHOLDS
    assert PreferencesWindow._BAR_THRESHOLDS is widgets.MIC_BAR_THRESHOLDS
    assert SessionBase._LEVEL_BARS is widgets.MIC_BARS
    assert PreferencesWindow._BARS is widgets.MIC_BARS


def test_full_scale_still_means_full():
    assert mic_level_from_rms(MIC_LEVEL_FULL_SCALE) == pytest.approx(1.0)
    assert mic_level_from_rms(MIC_LEVEL_FULL_SCALE * 4) == pytest.approx(1.0)
    assert mic_level_from_rms(0.0) == 0.0
    assert widgets.mic_level_bar(0.0) == widgets.MIC_BARS[0]
    assert widgets.mic_level_bar(99_999.0) == widgets.MIC_BARS[-1]
