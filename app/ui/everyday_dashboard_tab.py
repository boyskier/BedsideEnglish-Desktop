"""UI-03A — the Everyday English home tab.

Port of Android ``ui/screens/EverydayDashboardScreen.kt``. Replaces (not
extends) the clinical ``DashboardTab`` at the home slot when the learner has
chosen the Everyday-only track (UI-15) — Android swaps the whole screen at
``currentTab == 0``, not a conditional branch inside one screen, and the
Kotlin source comment is explicit that this is deliberate: "a separate home
surface so the full-feature dashboard stays pixel-stable." Mirrored here as a
genuinely separate tab class rather than an `if` inside ``DashboardTab``.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from app.db import queries
from app.i18n import t
from app.ui import theme

_FEATURE_CARDS = [
    ("survival", "dash_everyday.card_survival", "✈", "Survival English",
     "dash_everyday.card_survival_desc",
     "Random real-life moments — the AI speaks first, like real life does."),
    ("listening", "dash_everyday.card_listening", "🎧", "Listening Lab",
     "dash_everyday.card_listening_desc",
     "Train your ear on accents, pace, and natural connected speech."),
    # Free Talk sits between Listening Lab and the Lounge, as on Android's
    # Everyday home; the description is the panel's own intro line.
    ("free_talk", "tab.free_talk", "🗣", "Free Talk",
     "free_talk.intro",
     "Talk about anything you like. Your partner keeps every reply to one short line, "
     "so you do most of the talking."),
    ("lounge", "dash_everyday.card_lounge", "☕", "Free English Lounge",
     "dash_everyday.card_lounge_desc",
     "Open-ended small talk with no case to follow."),
    ("say_it_everyday", "dash_everyday.card_say_it", "💬", "Say It: Everyday",
     "dash_everyday.card_say_it_desc",
     "Listen-and-repeat drilling for the phrases you keep."),
    ("pronunciation_lab", "dash_everyday.card_pron", "🎙", "Pronunciation Lab",
     "dash_everyday.card_pron_desc",
     "Minimal-pair drills for sounds that get misheard."),
]


class EverydayDashboardTab:
    def __init__(
        self,
        notebook: ttk.Notebook,
        on_start_conversation: Optional[Callable[[], None]] = None,
        on_open_practice_mode: Optional[Callable[[str], None]] = None,
        on_change_experience: Optional[Callable[[], None]] = None,
    ) -> None:
        p = theme.PALETTE
        self.frame = tk.Frame(notebook, bg=p["bg"])
        self._on_start_conversation = on_start_conversation
        self._on_open_practice_mode = on_open_practice_mode
        self._on_change_experience = on_change_experience
        self._build_ui()
        self.frame.after(150, self.refresh)
        notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed, add="+")

    def _on_tab_changed(self, event) -> None:
        try:
            if event.widget.select() == str(self.frame):
                self.refresh()
        except Exception:
            pass

    # ── build ────────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        p = theme.PALETTE
        # Scrolls rather than clips: with the Free Talk card the list no longer
        # fits a default-height window (the last cards and the "Change practice
        # experience" button were cut off below the fold).
        from app.ui.widgets import ScrollableFrame
        self._scroll = ScrollableFrame(self.frame, bg=p["bg"])
        self._scroll.pack(fill=tk.BOTH, expand=True)
        shell = tk.Frame(self._scroll.scrollable_frame, bg=p["bg"])
        self._shell = shell
        shell.pack(fill=tk.BOTH, expand=True, padx=16, pady=14)

        tk.Label(shell, text=t("dash_everyday.title", "Everyday English"),
                  font=theme.font(16, "bold"), bg=p["bg"], fg=p["text"],
                  anchor="w").pack(fill=tk.X)
        tk.Label(shell, text=t("dash_everyday.subtitle",
                                "Real-life conversation practice, not exam drilling."),
                  font=theme.font(10), bg=p["bg"], fg=p["text_muted"],
                  anchor="w").pack(fill=tk.X, pady=(0, 12))

        # ── Primary CTA card ────────────────────────────────────────────────
        cta = tk.Frame(shell, bg=p["primary"], relief=tk.FLAT, bd=0)
        cta.pack(fill=tk.X, pady=(0, 10))
        cta_inner = tk.Frame(cta, bg=p["primary"])
        cta_inner.pack(fill=tk.X, padx=20, pady=16)
        tk.Label(cta_inner, text=t("dash_everyday.start_badge", "START HERE"),
                  font=theme.font(8, "bold"), bg=p["primary"], fg=p["brand_tint"]).pack(
            anchor="w")
        self._cta_headline = tk.Label(
            cta_inner, text=t("dash_everyday.cta_headline", "Have a real-life conversation"),
            font=theme.font(13, "bold"), bg=p["primary"], fg=p["on_primary"], anchor="w")
        self._cta_headline.pack(anchor="w", pady=(4, 10))
        ttk.Button(cta_inner, text=t("dash_everyday.cta_button", "▶  Start a conversation"),
                   style=theme.ACCENT_BUTTON, command=self._start_conversation).pack(anchor="w")

        # ── Stat tiles ──────────────────────────────────────────────────────
        stats = tk.Frame(shell, bg=p["bg"])
        stats.pack(fill=tk.X, pady=(0, 10))
        stats.columnconfigure((0, 1, 2), weight=1, uniform="stat")
        self._sessions_tile = self._stat_tile(
            stats, 0, t("dash_everyday.stat_sessions", "Everyday sessions"))
        self._streak_tile = self._stat_tile(
            stats, 1, t("dash_everyday.stat_streak", "Day streak"))
        self._kept_tile = self._stat_tile(
            stats, 2, t("dash_everyday.stat_kept", "Phrases kept"))

        # ── Feature cards ───────────────────────────────────────────────────
        tk.Label(shell, text=t("dash_everyday.explore", "Explore practice"),
                  font=theme.font(9, "bold"), bg=p["bg"], fg=p["text_muted"],
                  anchor="w").pack(fill=tk.X, pady=(4, 4))
        for mode, key, icon, default_title, desc_key, default_desc in _FEATURE_CARDS:
            self._feature_card(shell, mode, icon, t(key, default_title),
                                t(desc_key, default_desc))

        ttk.Button(
            shell, text=t("dash_everyday.change_experience", "Change practice experience"),
            command=self._change_experience,
        ).pack(fill=tk.X, pady=(10, 0))

    def _stat_tile(self, parent: tk.Frame, col: int, caption: str) -> dict:
        p = theme.PALETTE
        box = tk.Frame(parent, bg=p["surface"], highlightthickness=1,
                       highlightbackground=p["border"])
        box.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 6, 0))
        num = tk.Label(box, text="—", font=theme.font(16, "bold"), bg=p["surface"],
                        fg=p["primary"])
        num.pack(pady=(10, 0))
        tk.Label(box, text=caption, font=theme.font(8), bg=p["surface"],
                  fg=p["text_muted"]).pack(pady=(0, 8))
        return {"box": box, "num": num}

    def _feature_card(self, parent: tk.Frame, mode: str, icon: str, title: str, desc: str) -> None:
        p = theme.PALETTE
        card = tk.Frame(parent, bg=p["surface"], highlightthickness=1,
                        highlightbackground=p["border"], cursor="hand2")
        card.pack(fill=tk.X, pady=3)
        row = tk.Frame(card, bg=p["surface"])
        row.pack(fill=tk.X, padx=12, pady=10)
        tk.Label(row, text=icon, font=theme.font(14), bg=p["surface"]).pack(side=tk.LEFT)
        text_col = tk.Frame(row, bg=p["surface"])
        text_col.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10, 0))
        tk.Label(text_col, text=title, font=theme.font(10, "bold"), bg=p["surface"],
                  fg=p["text"], anchor="w").pack(fill=tk.X)
        tk.Label(text_col, text=desc, font=theme.font(8), bg=p["surface"],
                  fg=p["text_muted"], anchor="w", wraplength=480, justify=tk.LEFT).pack(fill=tk.X)
        tk.Label(row, text="→", font=theme.font(12), bg=p["surface"],
                  fg=p["text_subtle"]).pack(side=tk.RIGHT)

        def _open(_e=None, m=mode) -> None:
            if self._on_open_practice_mode:
                self._on_open_practice_mode(m)

        for w in (card, row, text_col):
            w.bind("<Button-1>", _open)
            for child in w.winfo_children():
                child.bind("<Button-1>", _open)

    # ── actions ──────────────────────────────────────────────────────────────

    def _start_conversation(self) -> None:
        if self._on_start_conversation:
            self._on_start_conversation()

    def _change_experience(self) -> None:
        if self._on_change_experience:
            self._on_change_experience()

    # ── refresh ──────────────────────────────────────────────────────────────

    def refresh(self) -> None:
        p = theme.PALETTE
        sessions = queries.get_everyday_sessions_analyzed()
        streak = queries.get_streak()
        kept = self._kept_count()

        self._sessions_tile["num"].config(text=str(sessions))
        self._streak_tile["num"].config(
            text=(f"🔥 {streak}" if streak else "0"),
            fg=(p["primary"] if streak else p["text_subtle"]),
        )
        self._kept_tile["num"].config(text=str(kept))

        if queries.get_setting("voice_backend", "gemini") == "demo":
            self._cta_headline.config(
                text=t("dash_everyday.cta_headline_demo", "Try a demo conversation"))
        else:
            self._cta_headline.config(
                text=t("dash_everyday.cta_headline", "Have a real-life conversation"))

    @staticmethod
    def _kept_count() -> int:
        from app.analysis import my_phrasebook
        phrases = my_phrasebook.read(queries.get_setting(my_phrasebook.SETTING_KEY, "[]"))
        return len(phrases)
