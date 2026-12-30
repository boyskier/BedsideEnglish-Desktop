"""Filter chips that wrap — the desktop counterpart of Compose's ``FlowRow`` of
``FilterChip``s (used by the Nursing picker's goal/task rows and the Free Talk
panel's topic suggestions).

tkinter has no wrapping layout manager, so :class:`ChipFlow` places its chips
on a grid and re-flows them whenever its width changes. Chips are plain labels
on the brand palette (selected = filled brand tint with primary ink), keyboard
reachable, and re-rendered from data: callers pass the full chip list each time
state changes rather than mutating individual chips.
"""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Hashable, Optional, Sequence

from app.ui import theme

#: Width assumed before the widget has been laid out (e.g. under a withdrawn
#: root in tests), so the first render is a sensible wrap rather than one chip
#: per row.
_FALLBACK_WIDTH = 720


class ChipFlow(tk.Frame):
    """A wrapping row of toggle chips.

    ``set_chips([(key, label, selected), …], on_click)`` replaces the content;
    ``on_click(key)`` is called when a chip is clicked or activated with
    Return/Space.
    """

    def __init__(self, parent: tk.Widget, bg: Optional[str] = None, gap: int = 6) -> None:
        self._palette = theme.PALETTE
        self._bg = bg or self._palette["bg"]
        super().__init__(parent, bg=self._bg)
        self._gap = gap
        self._chips: list[tk.Label] = []
        self._keys: list[Hashable] = []
        self._last_width = 0
        self.bind("<Configure>", self._on_configure)

    # ── content ──────────────────────────────────────────────────────────────

    def set_chips(
        self,
        chips: Sequence[tuple[Hashable, str, bool]],
        on_click: Callable[[Hashable], None],
    ) -> None:
        for chip in self._chips:
            chip.destroy()
        self._chips = []
        self._keys = []
        p = self._palette
        for key, label, selected in chips:
            chip = tk.Label(
                self, text=label, font=theme.font(9, "bold" if selected else None),
                bg=p["brand_tint"] if selected else p["surface"],
                fg=p["primary"] if selected else p["text_muted"],
                padx=12, pady=5, cursor="hand2", takefocus=True,
                highlightthickness=1,
                highlightbackground=p["primary_bright"] if selected else p["border"],
                highlightcolor=p["primary_bright"],
            )
            chip.bind("<Button-1>", lambda _e, k=key: on_click(k))
            chip.bind("<Return>", lambda _e, k=key: on_click(k))
            chip.bind("<space>", lambda _e, k=key: (on_click(k), "break")[1])
            chip.chip_key = key  # type: ignore[attr-defined]
            chip.chip_selected = bool(selected)  # type: ignore[attr-defined]
            self._chips.append(chip)
            self._keys.append(key)
        self._reflow(force=True)

    def chip_labels(self) -> list[str]:
        return [str(chip.cget("text")) for chip in self._chips]

    def selected_keys(self) -> list[Hashable]:
        return [chip.chip_key for chip in self._chips  # type: ignore[attr-defined]
                if chip.chip_selected]  # type: ignore[attr-defined]

    def click(self, key: Hashable) -> None:
        """Activate the chip with ``key`` (what a mouse click does) — for tests
        and keyboard shortcuts."""
        for chip in self._chips:
            if chip.chip_key == key:  # type: ignore[attr-defined]
                chip.event_generate("<Button-1>")
                return
        raise KeyError(key)

    # ── layout ───────────────────────────────────────────────────────────────

    def _on_configure(self, event) -> None:
        if event.widget is self and abs(event.width - self._last_width) > 2:
            self._reflow()

    def _available_width(self) -> int:
        width = self.winfo_width()
        return width if width > 40 else _FALLBACK_WIDTH

    def _reflow(self, force: bool = False) -> None:
        width = self._available_width()
        if not force and width == self._last_width:
            return
        self._last_width = width
        # ``place`` rather than ``grid``: grid columns are shared between rows,
        # which would line the chips up in a table instead of flowing them.
        x = y = 0
        row_height = 0
        for chip in self._chips:
            chip_w, chip_h = chip.winfo_reqwidth(), chip.winfo_reqheight()
            if x > 0 and x + chip_w > width:
                x = 0
                y += row_height + self._gap
                row_height = 0
            chip.place(x=x, y=y)
            x += chip_w + self._gap
            row_height = max(row_height, chip_h)
        # Placed children do not size their parent, so the height is set here.
        self.configure(height=(y + row_height) if self._chips else 1)
