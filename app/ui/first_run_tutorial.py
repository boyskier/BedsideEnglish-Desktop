"""UI-14 — two independent one-time first-impression devices sharing one
"seen" flag pattern: a home-tour spotlight sequence and the English-first
intro dialog for a learner's first Patient Encounter.

Port of Android `ui/screens/FirstRunTutorial.kt` + `EnglishFirstIntroDialog.kt`.
tkinter has no built-in "hole punched in a scrim" primitive, so the tour uses
the simplified alternative the spec itself recommends (docs/parity/specs/UI-14.md
§데스크톱 구현 메모): a highlighted border around the target widget instead of
a darkened full-screen scrim.

Desktop's nav rail has no Pronunciation Lab (UI-05) or Coach FAB destination
yet, so the step list is adapted to what actually exists today: Welcome →
Home → Practice → My Mistakes (SRS) → History → Help.
"""
from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from tkinter import ttk
from typing import Callable, Optional

from app.db import queries

KEY_HOME_TOUR_SEEN = "home_tour_seen"
KEY_ENGLISH_FIRST_INTRO_SEEN = "english_first_intro_seen"
KEY_OPENING_SCAFFOLD_SEEN = "opening_scaffold_seen"


@dataclass(frozen=True)
class TourStep:
    title: str
    body: str
    #: None for the target-less welcome step (card centers on screen).
    target: Optional[tk.Widget] = None


def should_show_home_tour(active_session: bool) -> bool:
    """Android: `showHomeTour && !activeSession.isActive && practiceExperience
    == ALL_FEATURES` — Everyday-English-only learners see a different control
    layout (UI-03), so the tour's nav targets wouldn't line up for them."""
    if active_session:
        return False
    from app.practice_experience import ALL_FEATURES, effective_experience
    if effective_experience() != ALL_FEATURES:
        return False
    return queries.get_setting(KEY_HOME_TOUR_SEEN, "false") != "true"


def mark_home_tour_seen() -> None:
    queries.set_setting(KEY_HOME_TOUR_SEEN, "true")


def should_show_english_first_intro() -> bool:
    return queries.get_setting(KEY_ENGLISH_FIRST_INTRO_SEEN, "false") != "true"


def mark_english_first_intro_seen() -> None:
    queries.set_setting(KEY_ENGLISH_FIRST_INTRO_SEEN, "true")


def should_show_opening_scaffold() -> bool:
    """UI-18's Opening Scaffold card: a lifetime-once primer (Android:
    ``Coach.KEY_OPENING_SCAFFOLD``), not a per-session one — a learner who has
    already seen it doesn't need the literal opening line handed to them
    again on their fifth encounter."""
    return queries.get_setting(KEY_OPENING_SCAFFOLD_SEEN, "false") != "true"


def mark_opening_scaffold_seen() -> None:
    queries.set_setting(KEY_OPENING_SCAFFOLD_SEEN, "true")


class HomeTourOverlay:
    """A sequence of small captioned popups, each anchored beside one nav
    target and outlining it, Next/Back/Skip-driven. `on_finish` fires once,
    whether the learner completed every step or skipped — Android does not
    distinguish the two for the "seen" flag (docs §액션)."""

    def __init__(self, parent: tk.Misc, steps: list[TourStep],
                 on_finish: Optional[Callable[[], None]] = None):
        self._parent = parent
        self._steps = steps
        self._on_finish = on_finish
        self._index = 0
        self._popup: Optional[tk.Toplevel] = None
        self._highlight: Optional[tk.Toplevel] = None
        if steps:
            self._show_step(0)

    def _show_step(self, index: int) -> None:
        self._clear_widgets()
        self._index = max(0, min(index, len(self._steps) - 1))
        step = self._steps[self._index]

        self._popup = tk.Toplevel(self._parent)
        self._popup.overrideredirect(True)
        self._popup.attributes("-topmost", True)
        self._popup.configure(bg="#111827")
        self._popup.grab_set()  # absorbs clicks elsewhere, per spec's "tap absorbed"

        from app.i18n import t
        card = tk.Frame(self._popup, bg="#111827")
        card.pack(padx=1, pady=1)
        tk.Label(card, text=step.title, font=("Segoe UI", 11, "bold"), bg="#111827",
                 fg="#ffffff", wraplength=280, justify=tk.LEFT).pack(
            anchor="w", padx=14, pady=(12, 4))
        tk.Label(card, text=step.body, font=("Segoe UI", 9), bg="#111827", fg="#d1d5db",
                 wraplength=280, justify=tk.LEFT).pack(anchor="w", padx=14, pady=(0, 8))

        dots = tk.Frame(card, bg="#111827")
        dots.pack(anchor="w", padx=14, pady=(0, 8))
        for i in range(len(self._steps)):
            tk.Label(dots, text="●", font=("Segoe UI", 8), bg="#111827",
                     fg="#60a5fa" if i == self._index else "#4b5563").pack(side=tk.LEFT, padx=1)

        btn_row = tk.Frame(card, bg="#111827")
        btn_row.pack(fill=tk.X, padx=14, pady=(0, 12))
        is_last = self._index == len(self._steps) - 1
        if self._index > 0:
            ttk.Button(btn_row, text=t("tour.back", "Back"), command=self._back).pack(side=tk.LEFT)
        ttk.Button(
            btn_row, text=t("tour.done", "Done") if is_last else t("tour.next", "Next"),
            command=self._finish if is_last else self._next,
        ).pack(side=tk.RIGHT)
        if not is_last:
            skip = tk.Label(card, text=t("tour.skip", "Skip"), font=("Segoe UI", 8, "underline"),
                             bg="#111827", fg="#9ca3af", cursor="hand2")
            skip.pack(anchor="e", padx=14, pady=(0, 10))
            skip.bind("<Button-1>", lambda _e: self._finish())

        self._position_popup(step)
        self._highlight_target(step)

    def _position_popup(self, step: TourStep) -> None:
        self._popup.update_idletasks()
        w, h = self._popup.winfo_reqwidth(), self._popup.winfo_reqheight()
        if step.target is None or not step.target.winfo_exists():
            root = self._parent.winfo_toplevel()
            x = root.winfo_rootx() + (root.winfo_width() - w) // 2
            y = root.winfo_rooty() + (root.winfo_height() - h) // 2
        else:
            tx = step.target.winfo_rootx()
            ty = step.target.winfo_rooty()
            th = step.target.winfo_height()
            root = self._parent.winfo_toplevel()
            x = min(tx + step.target.winfo_width() + 8,
                    root.winfo_rootx() + root.winfo_width() - w - 8)
            y = ty
            if y + h > root.winfo_rooty() + root.winfo_height():
                y = max(root.winfo_rooty(), ty + th - h)
        self._popup.geometry(f"{w}x{h}+{max(x, 0)}+{max(y, 0)}")

    def _highlight_target(self, step: TourStep) -> None:
        if step.target is None or not step.target.winfo_exists():
            return
        try:
            hl = tk.Toplevel(self._parent)
            hl.overrideredirect(True)
            hl.attributes("-topmost", True)
            hl.attributes("-alpha", 0.0)
            x, y = step.target.winfo_rootx(), step.target.winfo_rooty()
            w, h = step.target.winfo_width(), step.target.winfo_height()
            hl.geometry(f"{w + 4}x{h + 4}+{x - 2}+{y - 2}")
            canvas = tk.Canvas(hl, width=w + 4, height=h + 4, bg="#111827",
                               highlightthickness=0)
            canvas.pack()
            canvas.create_rectangle(1, 1, w + 2, h + 2, outline="#2563eb", width=2)
            hl.attributes("-alpha", 1.0)
            self._highlight = hl
        except tk.TclError:
            self._highlight = None

    def _clear_widgets(self) -> None:
        for widget in (self._popup, self._highlight):
            if widget is not None:
                try:
                    widget.destroy()
                except tk.TclError:
                    pass
        self._popup = None
        self._highlight = None

    def _next(self) -> None:
        self._show_step(self._index + 1)

    def _back(self) -> None:
        self._show_step(self._index - 1)

    def _finish(self) -> None:
        self._clear_widgets()
        mark_home_tour_seen()
        if self._on_finish is not None:
            self._on_finish()


def build_home_tour_steps(
    home_target: Optional[tk.Widget], practice_target: Optional[tk.Widget],
    srs_target: Optional[tk.Widget], history_target: Optional[tk.Widget],
    help_target: Optional[tk.Widget], pron_lab_target: Optional[tk.Widget] = None,
) -> list[TourStep]:
    """Welcome → Home → Practice → Pronunciation Lab → SRS ("My Mistakes") →
    History → Help. Android's COACH_FAB step is still omitted — desktop has
    no coach FAB destination."""
    from app.i18n import t
    steps = [
        TourStep(t("tour.welcome_title", "Welcome!"),
                 t("tour.welcome_body", "A quick look at where everything lives."), None),
    ]
    for target, title_key, title_default, body_key, body_default in [
        (home_target, "tour.home_title", "Home", "tour.home_body",
         "Your dashboard — daily missions and progress at a glance."),
        (practice_target, "tour.practice_title", "Practice", "tour.practice_body",
         "Start a Patient Encounter or any other practice mode here."),
        (pron_lab_target, "tour.pron_lab_title", "Pronunciation Lab", "tour.pron_lab_body",
         "Every pronunciation finding, always drillable — not just right after a session."),
        (srs_target, "tour.srs_title", "My Mistakes", "tour.srs_body",
         "Every corrected error lands here for spaced review."),
        (history_target, "tour.history_title", "History", "tour.history_body",
         "Every past session, with feedback you can revisit anytime."),
        (help_target, "tour.help_title", "Help", "tour.help_body",
         "Guides, this tour again, and app info live here."),
    ]:
        if target is not None:
            steps.append(TourStep(t(title_key, title_default), t(body_key, body_default), target))
    return steps


def show_english_first_intro(parent: tk.Misc) -> None:
    """A one-time acknowledgement, not a choice — Encounter sessions are
    graded on spoken English, not medical knowledge, and Android's own
    experience is that learners assume otherwise until told."""
    from app.i18n import t
    dlg = tk.Toplevel(parent)
    dlg.title(t("intro.english_first_title", "Before you start"))
    dlg.resizable(False, False)
    dlg.transient(parent.winfo_toplevel())
    dlg.grab_set()

    tk.Label(dlg, text="🎙", font=("Segoe UI", 24), bg="#ffffff").pack(pady=(18, 4))
    tk.Label(dlg, text=t("intro.english_first_title", "Before you start"),
             font=("Segoe UI", 12, "bold")).pack(padx=24)
    tk.Label(dlg, text=t("intro.english_first_p1",
                          "This app does not grade your medical knowledge."),
             font=("Segoe UI", 9), wraplength=380, justify=tk.LEFT).pack(padx=24, pady=(10, 4))
    tk.Label(dlg, text=t("intro.english_first_p2",
                          "The patient case gives you the clinical facts you need."),
             font=("Segoe UI", 9), wraplength=380, justify=tk.LEFT).pack(padx=24, pady=(0, 4))
    tk.Label(dlg, text=t("intro.english_first_p3",
                          "What's being evaluated is how clearly you communicate it in English."),
             font=("Segoe UI", 10, "bold"), fg="#1d4ed8", wraplength=380,
             justify=tk.LEFT).pack(padx=24, pady=(0, 14))

    def close():
        mark_english_first_intro_seen()
        dlg.destroy()

    ttk.Button(dlg, text=t("intro.got_it", "Got it"), command=close).pack(pady=(0, 18))
    dlg.protocol("WM_DELETE_WINDOW", close)
    from app.ui import dialogs
    dialogs.place_window(dlg, parent)
