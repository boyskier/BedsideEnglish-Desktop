"""UI-12 · Voice waveform (docs/parity/specs/UI-12.md, `VoiceWaveform.kt`).

A 15-bar level meter for "is the app actually hearing me right now" — not a
decorative visualizer. When ``active`` is False or the level is near zero,
the bars sink to a flat centerline: that flattening *is* the signal that this
turn isn't reaching the model, not a rendering glitch.
"""
from __future__ import annotations

import math
import tkinter as tk

from app.ui import theme

BAR_COUNT = 15
_MIN_ALPHA = 0.18
_MAX_ALPHA = 1.0
_TICK_MS = 80


def _blend(bg_hex: str, fg_hex: str, alpha: float) -> str:
    """Simulates alpha by interpolating fg toward bg — tkinter has no real
    alpha compositing for canvas fills."""
    alpha = max(0.0, min(1.0, alpha))
    bg = bg_hex.lstrip("#")
    fg = fg_hex.lstrip("#")
    out = []
    for i in (0, 2, 4):
        b = int(bg[i:i + 2], 16)
        f = int(fg[i:i + 2], 16)
        out.append(round(b + (f - b) * alpha))
    return "#{:02x}{:02x}{:02x}".format(*out)


def _bell_envelope(index: int, count: int) -> float:
    """Highest at the center bar, tapering toward the edges (§표시 정보)."""
    center = (count - 1) / 2
    distance = abs(index - center) / center if center else 0.0
    return max(0.15, 1.0 - distance ** 2)


class VoiceWaveform(tk.Canvas):
    def __init__(self, parent, *, width: int = 150, height: int = 32,
                reduced_motion: bool = False, **kwargs):
        p = theme.PALETTE
        bg = kwargs.pop("bg", p["surface"])
        super().__init__(parent, width=width, height=height, bg=bg,
                         highlightthickness=0, **kwargs)
        self._bg = bg
        self._fg = p["primary_bright"]
        self._level = 0.0
        self._active = False
        self._reduced_motion = reduced_motion
        self._tick = 0
        self._after_id: str | None = None
        self._bar_ids: list[int] = []
        self._build_bars()
        self._schedule_tick()

    def _build_bars(self) -> None:
        width = int(self["width"])
        height = int(self["height"])
        gap = width / BAR_COUNT
        bar_width = max(2, gap * 0.6)
        for i in range(BAR_COUNT):
            x = i * gap + gap / 2
            bar_id = self.create_rectangle(
                x - bar_width / 2, height / 2, x + bar_width / 2, height / 2,
                fill=self._bg, outline="")
            self._bar_ids.append(bar_id)

    def set_level(self, level: float, active: bool) -> None:
        """``level`` is 0..1 loudness of audio actually being sent to the
        provider — not the raw microphone signal (§표시 정보)."""
        self._level = max(0.0, min(1.0, level))
        self._active = active

    def set_reduced_motion(self, reduced: bool) -> None:
        self._reduced_motion = reduced

    def _schedule_tick(self) -> None:
        self._redraw()
        if not self._reduced_motion:
            self._tick += 1
        self._after_id = self.after(_TICK_MS, self._schedule_tick)

    def _redraw(self) -> None:
        height = int(self["height"])
        mid = height / 2
        level = self._level if self._active else 0.0
        for i, bar_id in enumerate(self._bar_ids):
            envelope = _bell_envelope(i, BAR_COUNT)
            if self._reduced_motion:
                shimmer = 1.0
            else:
                shimmer = 0.85 + 0.15 * math.sin(self._tick * 0.3 + i * 0.7)
            magnitude = level * envelope * shimmer
            bar_height = max(2.0, magnitude * (height - 4))
            alpha = _MIN_ALPHA + (_MAX_ALPHA - _MIN_ALPHA) * level if self._active else 0.0
            color = _blend(self._bg, self._fg, alpha) if alpha > 0 else self._bg
            self.coords(bar_id, self.coords(bar_id)[0], mid - bar_height / 2,
                       self.coords(bar_id)[2], mid + bar_height / 2)
            self.itemconfig(bar_id, fill=color)

    def destroy(self) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        super().destroy()
