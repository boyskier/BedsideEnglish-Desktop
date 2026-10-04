"""UI-18 — the Live Checklist Card.

Port of Android's ``LiveChecklistCard``. Renders the rows
``app.analysis.coverage_engine.checklist_rows``/``condensed_checklist_rows``
already classified — this module is display only, no coverage logic.

"Not a binary check, but how it's known": each row shows one of 4 states
(confident / possible / patient-volunteered / not yet asked) rather than a
plain checkbox, and the default view is condensed (confirmed + possible +
one next row) with a "Show more" to reveal the rest — see the spec card for
why (a fully-open, always-correct-looking checklist reads as an answer key).
"""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Mapping, Optional, Sequence

from app.analysis.coverage_engine import (
    CONFIDENT, NOT_ASKED, PATIENT_VOLUNTEERED, POSSIBLE, condensed_checklist_rows,
)
from app.i18n import t
from app.ui import theme

_STATE_STYLE = {
    CONFIDENT: ("✓", "#15803d", "#f0fdf4"),
    POSSIBLE: ("~", "#b45309", "#fffbeb"),
    PATIENT_VOLUNTEERED: ("i", "#1d4ed8", "#eff6ff"),
    NOT_ASKED: ("○", "#9ca3af", "#f9fafb"),
}


class LiveChecklistCard(tk.Frame):
    """``on_row_tap(objective)`` fires when a row is clicked — the caller
    decides whether/how to apply a manual correction (only single-domain
    objectives can propagate one into the coverage tracker; see
    ``ObjectiveRule.propagates_manual_tick``), then calls :meth:`set_rows`
    again with the recomputed evidence.
    """

    def __init__(self, parent: tk.Widget, on_row_tap: Optional[Callable[[str], None]] = None):
        p = theme.PALETTE
        super().__init__(parent, bg=p["surface"], highlightthickness=1,
                         highlightbackground=p["border"])
        self._on_row_tap = on_row_tap
        self._rows: list[Mapping] = []
        self._expanded = False

        header = tk.Frame(self, bg=p["surface"])
        header.pack(fill=tk.X, padx=10, pady=(8, 2))
        tk.Label(header, text=t("checklist.live_title", "What you've covered"),
                 font=theme.font(9, "bold"), bg=p["surface"], fg=p["text"]).pack(side=tk.LEFT)
        self._more_link = tk.Label(
            header, text="", font=theme.font(8, "underline"), bg=p["surface"],
            fg=p["primary"], cursor="hand2")
        self._more_link.pack(side=tk.RIGHT)
        self._more_link.bind("<Button-1>", lambda e: self._toggle_expanded())

        self._rows_frame = tk.Frame(self, bg=p["surface"])
        self._rows_frame.pack(fill=tk.X, padx=6, pady=(0, 6))

    def set_rows(self, rows: Sequence[Mapping]) -> None:
        self._rows = list(rows)
        self._render()

    def _toggle_expanded(self) -> None:
        self._expanded = not self._expanded
        self._render()

    def _render(self) -> None:
        p = theme.PALETTE
        for child in self._rows_frame.winfo_children():
            child.destroy()

        visible = self._rows if self._expanded else condensed_checklist_rows(self._rows)
        for row in visible:
            symbol, color, bg = _STATE_STYLE[row["state"]]
            row_frame = tk.Frame(self._rows_frame, bg=bg, cursor="hand2")
            row_frame.pack(fill=tk.X, pady=1)
            tk.Label(row_frame, text=symbol, font=theme.font(9, "bold"),
                     bg=bg, fg=color, width=2).pack(side=tk.LEFT, padx=(4, 0))
            tk.Label(row_frame, text=row["objective"], font=theme.font(9),
                     bg=bg, fg=p["text"], anchor="w", wraplength=440,
                     justify=tk.LEFT).pack(side=tk.LEFT, fill=tk.X, expand=True, pady=2)
            objective = row["objective"]
            row_frame.bind("<Button-1>", lambda e, o=objective: self._tap(o))
            for child in row_frame.winfo_children():
                child.bind("<Button-1>", lambda e, o=objective: self._tap(o))

        hidden_count = len(self._rows) - len(condensed_checklist_rows(self._rows))
        if hidden_count > 0:
            self._more_link.config(
                text=(t("checklist.show_less", "Show less") if self._expanded
                      else t("checklist.show_more", "Show {n} more", n=hidden_count)))
        else:
            self._more_link.config(text="")

    def _tap(self, objective: str) -> None:
        if self._on_row_tap:
            self._on_row_tap(objective)
