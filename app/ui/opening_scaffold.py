"""UI-18 — the Opening Scaffold card.

Port of Android's ``OpeningScaffoldCard`` (``MainActivity.kt``): a literal,
sayable first line handed to a learner facing an empty transcript with an
open mic — "the moment in the whole funnel with the most leverage" per the
spec card. Shown at most once per install (see
``first_run_tutorial.should_show_opening_scaffold``), and — per the same
spec's mutual-exclusion requirement — carries the English-first framing
inline instead of that showing as a separate blocking dialog.
"""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

from app.i18n import t
from app.ui import dialogs, theme


class OpeningScaffoldCard(tk.Frame):
    def __init__(self, parent: tk.Widget, line: str, show_english_first_framing: bool,
                 on_hide: Optional[Callable[[], None]] = None):
        p = theme.PALETTE
        super().__init__(parent, bg=p["brand_tint"], highlightthickness=1,
                         highlightbackground=p["primary"])
        self._on_hide = on_hide

        body = tk.Frame(self, bg=p["brand_tint"])
        body.pack(fill=tk.X, padx=12, pady=10)

        if show_english_first_framing:
            tk.Label(
                body, text=t("intro.english_first_p3",
                             "What's being evaluated is how clearly you communicate it in English."),
                font=theme.font(9, "bold"), bg=p["brand_tint"], fg=p["primary"],
                wraplength=560, justify=tk.LEFT,
            ).pack(anchor="w", pady=(0, 6))

        tk.Label(
            body, text=t("coach.opening_scaffold.badge",
                        "YOUR FIRST SESSION — OPENING LINE READY"),
            font=theme.font(7, "bold"), bg=p["brand_tint"], fg=p["primary"],
        ).pack(anchor="w")
        tk.Label(
            body, text=f"“{line}”", font=theme.font(11, "bold"),
            bg=p["brand_tint"], fg=p["text"], wraplength=560, justify=tk.LEFT,
        ).pack(anchor="w", pady=(4, 2))
        tk.Label(
            body, text=t("coach.opening_scaffold.hint",
                        "Say it out loud — reading it is completely fine. This card only appears once."),
            font=theme.font(8), bg=p["brand_tint"], fg=p["text_muted"],
            wraplength=560, justify=tk.LEFT,
        ).pack(anchor="w", pady=(0, 8))

        btn_row = tk.Frame(body, bg=p["brand_tint"])
        btn_row.pack(anchor="w")
        dialogs.button(
            btn_row, t("coach.opening_scaffold.hear_it_first", "🔊 Hear it first"),
            lambda: self._hear_it(line), variant="neutral", bold=False,
        ).pack(side=tk.LEFT)
        dialogs.button(
            btn_row, t("coach.opening_scaffold.hide", "Hide"),
            self._hide, variant="ghost", bold=False,
        ).pack(side=tk.LEFT, padx=(8, 0))

    @staticmethod
    def _hear_it(line: str) -> None:
        from app.ui.redo_panel import speak
        speak(line)

    def _hide(self) -> None:
        self.pack_forget()
        if self._on_hide:
            self._on_hide()
