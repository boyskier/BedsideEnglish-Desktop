"""UI-18 — EndSessionSheet: the one place every "end this session" path lands.

Port of Android's ``EndSessionSheet``. Three explicit choices, none of them
silent: "Finish & analyze" is the primary path (filled, names the ~20s
grading wait so the AnalyzingScreen that follows isn't a surprise), "Keep
talking" just closes the sheet, and "Discard without analyzing" is a quiet,
danger-colored escape hatch that is never the default action.
"""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

from app.i18n import t
from app.ui import dialogs, theme


class EndSessionSheet:
    def __init__(self, parent: tk.Widget, *,
                 on_finish: Optional[Callable[[], None]] = None,
                 on_keep_talking: Optional[Callable[[], None]] = None,
                 on_discard: Optional[Callable[[], None]] = None):
        self._on_finish = on_finish
        self._on_keep_talking = on_keep_talking
        self._on_discard = on_discard

        p = theme.PALETTE
        self.win = tk.Toplevel(parent)
        self.win.title(t("session.end_sheet_title", "End session?"))
        self.win.configure(bg=p["bg"])
        self.win.resizable(False, False)
        scale = dialogs.dpi_scale(self.win)
        self.win.grab_set()
        # Closing the window (Alt+F4, the X button) is "Keep talking" — the
        # least destructive interpretation of an unclear dismissal, matching
        # the sheet's own "never assume the risky option" stance.
        self.win.protocol("WM_DELETE_WINDOW", self._keep_talking)

        tk.Label(self.win, text=t("session.end_sheet_title", "End session?"),
                 font=theme.font(12, "bold"), bg=p["bg"], fg=p["text"]).pack(
                     anchor="w", padx=int(20 * scale), pady=(int(16 * scale), int(12 * scale)))

        dialogs.button(
            self.win, t("session.end_sheet_finish", "Finish & analyze"),
            self._finish, variant="primary", scale=scale,
        ).pack(fill=tk.X, padx=int(20 * scale), pady=(0, 4))
        tk.Label(self.win, text=t("session.end_sheet_finish_hint",
                                  "Scoring, corrections, and review cards take about 20 seconds."),
                 font=theme.font(8), bg=p["bg"], fg=p["text_muted"]).pack(
                     anchor="w", padx=int(22 * scale), pady=(0, int(10 * scale)))

        dialogs.button(
            self.win, t("session.end_sheet_keep_talking", "Keep talking"),
            self._keep_talking, variant="neutral", scale=scale,
        ).pack(fill=tk.X, padx=int(20 * scale), pady=(0, int(10 * scale)))

        discard = tk.Label(
            self.win, text=t("session.end_sheet_discard", "Discard without analyzing"),
            font=theme.font(9, "underline"), bg=p["bg"], fg=p["danger"], cursor="hand2")
        discard.pack(anchor="center", pady=(0, int(16 * scale)))
        discard.bind("<Button-1>", lambda e: self._discard())

        dialogs.place_window(self.win, parent, scale=scale)

    def _finish(self) -> None:
        self.win.destroy()
        if self._on_finish:
            self._on_finish()

    def _keep_talking(self) -> None:
        self.win.destroy()
        if self._on_keep_talking:
            self._on_keep_talking()

    def _discard(self) -> None:
        self.win.destroy()
        if self._on_discard:
            self._on_discard()
