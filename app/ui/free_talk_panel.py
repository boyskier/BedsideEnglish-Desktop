"""Free Talk setup panel — pick (or type) today's topic and just talk.

Port of ``FreeTalkPanel`` in Android ``ui/screens/PracticeScreen.kt``. The
partner is held to one short line per turn by :mod:`app.analysis.free_talk`;
the topic is optional, so starting costs no more than one click.

The panel owns no session: it collects the topic and whether the learner
opened the scene-phrases preview, and calls ``on_start`` — the Lounge tab then
composes the session case (``free_talk.compose_session_case``) and runs it in
mode "lounge" with the ``free_talk`` rubric.

Desktop layout rather than Android's single phone column: the topic entry on
the left, the scene phrases, the scoring hint and the Start button on the
right, and the suggestion chips flowing across the full width underneath — so
the setup stays short and the transcript below keeps its height. While a
conversation is live the whole panel folds to one line naming the topic.
"""
from __future__ import annotations

import json
import random
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Mapping, Optional

from app.analysis import everyday_phrasebook as ephrase
from app.analysis import free_talk
from app.db import queries
from app.i18n import t
from app.ui import theme
from app.ui.chip_widgets import ChipFlow

_SURPRISE = "__surprise__"


class FreeTalkPanel(tk.Frame):
    def __init__(
        self,
        parent: tk.Widget,
        scenario: Optional[Mapping[str, Any]],
        on_start: Optional[Callable[[], None]] = None,
        rng: Optional[random.Random] = None,
    ) -> None:
        p = theme.PALETTE
        super().__init__(parent, bg=p["surface"], highlightthickness=1,
                         highlightbackground=p["border"])
        self.scenario = dict(scenario) if isinstance(scenario, Mapping) else None
        self._on_start = on_start
        self._rng = rng
        self._enabled = True
        self._preview_opened = False
        self._suggestions = free_talk.topic_suggestions(self.scenario)
        self._topic_var = tk.StringVar()
        self._placeholder_shown = False
        self._build()

    # ── state the Lounge tab reads ───────────────────────────────────────────

    @property
    def topic(self) -> str:
        """The trimmed topic ("" when the box is empty or showing its placeholder)."""
        if self._placeholder_shown:
            return ""
        return self._topic_var.get().strip()

    @property
    def preview_opened(self) -> bool:
        """True once the learner opened the scene-phrases card for this visit."""
        return self._preview_opened

    def set_topic(self, text: str) -> None:
        self._hide_placeholder()
        self._topic_var.set(free_talk.clamp_topic(text))
        if not self._topic_var.get() and not self._entry_has_focus():
            self._show_placeholder()
        self._render_chips()

    def _entry_has_focus(self) -> bool:
        try:
            return self.focus_get() is self._entry
        except (KeyError, tk.TclError):
            return False

    def reset_preview(self) -> None:
        """A finished session consumed the "previewed" marker; start clean."""
        self._preview_opened = False

    def set_enabled(self, enabled: bool) -> None:
        """Lock the setup while a conversation is live."""
        self._enabled = bool(enabled)
        state = tk.NORMAL if self._enabled else tk.DISABLED
        for widget in (self._entry, self._start_btn):
            try:
                widget.config(state=state)
            except tk.TclError:
                pass

    @property
    def compact(self) -> bool:
        return bool(self._compact_row.winfo_manager())

    def set_compact(self, compact: bool) -> None:
        """Fold the setup to one line (``Free Talk · <topic>``) or unfold it."""
        if compact:
            topic = self.topic
            self._compact_topic.config(
                text=(t("free_talk.compact_topic", "Topic: {topic}", topic=topic) if topic
                      else t("free_talk.compact_no_topic", "No topic — just chatting")))
            for frame in self._setup_frames:
                frame.grid_remove()
            self._compact_row.grid(row=0, column=0, columnspan=2, sticky="ew",
                                   padx=16, pady=8)
        else:
            self._compact_row.grid_remove()
            for frame in self._setup_frames:
                frame.grid()

    # ── build ────────────────────────────────────────────────────────────────

    def _build(self) -> None:
        p = theme.PALETTE
        self.columnconfigure(0, weight=3, uniform="ft")
        self.columnconfigure(1, weight=2, uniform="ft")

        left = tk.Frame(self, bg=p["surface"])
        left.grid(row=0, column=0, sticky="nsew", padx=(16, 8), pady=(12, 4))
        right = tk.Frame(self, bg=p["surface"])
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 16), pady=(12, 4))
        chip_row = tk.Frame(self, bg=p["surface"])
        chip_row.grid(row=1, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 10))
        self._setup_frames = (left, right, chip_row)

        # One-line stand-in shown while a conversation is live (set_compact).
        self._compact_row = tk.Frame(self, bg=p["surface"])
        tk.Label(self._compact_row, text=t("tab.free_talk", free_talk.TILE_LABEL),
                 font=theme.font(10, "bold"), bg=p["surface"], fg=p["primary"]).pack(
            side=tk.LEFT)
        self._compact_topic = tk.Label(
            self._compact_row, text="", font=theme.font(10), bg=p["surface"],
            fg=p["text_muted"], anchor="w")
        self._compact_topic.pack(side=tk.LEFT, padx=(10, 0), fill=tk.X, expand=True)

        tk.Label(left, text=t("tab.free_talk", free_talk.TILE_LABEL),
                 font=theme.font_title_large(), bg=p["surface"], fg=p["primary"],
                 anchor="w").pack(fill=tk.X)
        self._intro = tk.Label(
            left, text=t("free_talk.intro", free_talk.PANEL_INTRO), font=theme.font(10),
            bg=p["surface"], fg=p["text_muted"], anchor="w", justify=tk.LEFT, wraplength=520)
        self._intro.pack(fill=tk.X, pady=(2, 8))

        tk.Label(left, text=t("free_talk.topic_label", free_talk.TOPIC_FIELD_LABEL),
                 font=theme.font(9, "bold"), bg=p["surface"], fg=p["text"],
                 anchor="w").pack(fill=tk.X)
        self._entry = tk.Entry(
            left, textvariable=self._topic_var, font=theme.font(11), relief=tk.FLAT,
            bg=p["surface"], fg=p["text"], highlightthickness=1,
            highlightbackground=p["border"], highlightcolor=p["primary_bright"],
            insertbackground=p["text"])
        self._entry.pack(fill=tk.X, pady=(2, 8), ipady=5)
        self._entry.bind("<FocusIn>", lambda _e: self._hide_placeholder())
        self._entry.bind("<FocusOut>", lambda _e: self._on_focus_out())
        self._entry.bind("<Return>", lambda _e: self._start())
        self._topic_var.trace_add("write", self._on_topic_written)
        self._show_placeholder()

        self._pick_label = tk.Label(
            chip_row, text=t("free_talk.pick_label", free_talk.TOPIC_PICK_LABEL),
            font=theme.font(9, "bold"), bg=p["surface"], fg=p["text"], anchor="w")
        self._chips = ChipFlow(chip_row, bg=p["surface"])
        if self._suggestions:
            self._pick_label.pack(fill=tk.X)
            self._chips.pack(fill=tk.X, pady=(4, 0))
            self._render_chips()

        # Right column: what the session will be like, then the one action.
        self._preview_holder = tk.Frame(right, bg=p["surface"])
        self._preview_holder.pack(fill=tk.X)
        self.scene_phrases_card = None
        self._build_preview()

        self._hint = tk.Label(
            right, text=t("free_talk.scoring_hint", free_talk.SCORING_HINT),
            font=theme.font(9), bg=p["surface"], fg=p["text_muted"], anchor="w",
            justify=tk.LEFT, wraplength=340)
        self._hint.pack(fill=tk.X, pady=(8, 10))

        self._start_btn = ttk.Button(
            right, text=t("free_talk.start_btn", free_talk.START_LABEL),
            style=theme.SUCCESS_BUTTON, command=self._start)
        self._start_btn.pack(fill=tk.X)
        if self.scenario is None:
            # Android: `enabled = scenario != null`.
            self._start_btn.config(state=tk.DISABLED)
            tk.Label(right, text=t("free_talk.unavailable",
                                   "Free Talk content could not be loaded."),
                     font=theme.font(9), bg=p["surface"], fg=p["danger_strong"],
                     anchor="w").pack(fill=tk.X, pady=(6, 0))

        left.bind("<Configure>", self._on_left_resize)
        right.bind("<Configure>", self._on_right_resize)

    def _build_preview(self) -> None:
        """The scene-phrases card, exactly as Survival/Lounge show it before a
        session; absent when the phrasebook has nothing for this scene."""
        if self.scenario is None:
            return
        try:
            native = queries.get_setting("native_language", "en")
            phrases = ephrase.preview(
                ephrase.load_bank(native), json.dumps(self.scenario), native)
        except Exception:
            phrases = []
        if not phrases:
            return
        from app.ui.phrasebook_widgets import ScenePhrasesCard
        self.scene_phrases_card = ScenePhrasesCard(
            self._preview_holder, phrases, on_opened=self._on_preview_opened)
        self.scene_phrases_card.pack(fill=tk.X)

    def _on_preview_opened(self) -> None:
        self._preview_opened = True

    def _on_left_resize(self, event) -> None:
        try:
            self._intro.config(wraplength=max(260, event.width - 8))
        except tk.TclError:
            pass

    def _on_right_resize(self, event) -> None:
        try:
            self._hint.config(wraplength=max(220, event.width - 8))
        except tk.TclError:
            pass

    # ── topic box ────────────────────────────────────────────────────────────

    def _show_placeholder(self) -> None:
        if self._topic_var.get():
            return
        self._placeholder_shown = True
        self._topic_var.set(t("free_talk.topic_placeholder", free_talk.TOPIC_FIELD_PLACEHOLDER))
        self._entry.config(fg=theme.PALETTE["text_subtle"])

    def _hide_placeholder(self) -> None:
        if not self._placeholder_shown:
            return
        self._placeholder_shown = False
        self._topic_var.set("")
        self._entry.config(fg=theme.PALETTE["text"])

    def _on_focus_out(self) -> None:
        if not self._topic_var.get().strip():
            self._topic_var.set("")
            self._show_placeholder()

    def _on_topic_written(self, *_args) -> None:
        if self._placeholder_shown:
            return
        value = self._topic_var.get()
        clamped = free_talk.clamp_topic(value)
        if clamped != value:
            self._topic_var.set(clamped)  # re-enters once with the clamped text
            return
        self._render_chips()

    # ── chips ────────────────────────────────────────────────────────────────

    def _render_chips(self) -> None:
        if not self._suggestions:
            return
        current = self.topic
        chips = [(_SURPRISE, "⚄ " + t("free_talk.surprise", free_talk.SURPRISE_LABEL), False)]
        chips += [(suggestion, suggestion, current == suggestion)
                  for suggestion in self._suggestions]
        self._chips.set_chips(chips, self._on_chip)

    def _on_chip(self, key) -> None:
        if not self._enabled:
            return
        if key == _SURPRISE:
            self.surprise()
        else:
            self.set_topic(free_talk.toggle_topic(self.topic, str(key)))

    def surprise(self) -> None:
        """"Surprise me": a random suggestion other than the current topic."""
        self.set_topic(free_talk.surprise_topic(self._suggestions, self.topic, self._rng))

    @property
    def chips(self) -> ChipFlow:
        return self._chips

    # ── start ────────────────────────────────────────────────────────────────

    def _start(self) -> None:
        if not self._enabled or self.scenario is None:
            return
        if self._on_start is not None:
            self._on_start()
