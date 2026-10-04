"""UI-03 — the Everyday Phrasebook's shared widgets (chip, sheet, scene card,
recap card), reused across Survival/Lounge/Listening.

Port of Android ``ui/screens/EverydayPhrasebookUi.kt``. The engine
(``app/analysis/everyday_phrasebook.py``, LOG-02) is already complete — this
module is display only, mirroring how ``live_checklist.py`` sits over
``coverage_engine.py`` for Open Book's checklist.

Shares Open Book's staged-disclosure principle (one level at a time, no going
back, the finished sentence last) but is a **separate, additive surface** —
the desktop's existing ``session_base._build_phrase_helper`` cue card is a
different, older, always-flat mechanism gated by ``coaching_mode``/
``phrase_categories``/``suggested_questions`` on the case JSON (built before
LOG-02 existed, still used by Encounter's Foundations coaching). This module
does not replace it; Survival/Lounge show both where both apply.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional, Sequence

from app.analysis.everyday_phrasebook import (
    EverydayPhrase, PhrasebookCard, PhrasebookLevel, PhraseRegister,
)
from app.i18n import t
from app.ui import theme

# ── Register badge — CASUAL/NEUTRAL/POLITE ─────────────────────────────────
#
# Android's RegisterBadge reads colorScheme.tertiary/secondary/primary. Desktop
# has no secondary/tertiary token (DESIGN_TOKENS.md §1). CASUAL keeps Android's
# exact hue (tertiary = AccentAmber = desktop "accent"); POLITE keeps Android's
# exact hue (primary = hero blue = desktop "primary"). NEUTRAL cannot reuse a
# second blue: in DARK_PALETTE, "primary" and "primary_bright" are the same hex
# (#93b4ff — Android's dark primary is a single ink-only pastel, not a fill+ink
# pair), so a second blue token would make NEUTRAL and POLITE indistinguishable
# in dark mode. "purple" is the one spare token distinct from both accent and
# primary in *both* themes, so NEUTRAL uses it. Recorded in DESIGN_TOKENS.md §UI-03.
_REGISTER_TOKEN = {
    PhraseRegister.CASUAL: "accent",
    PhraseRegister.NEUTRAL: "purple",
    PhraseRegister.POLITE: "primary",
}

_REGISTER_LABEL = {
    PhraseRegister.CASUAL: ("phrasebook.register.casual", "Casual"),
    PhraseRegister.NEUTRAL: ("phrasebook.register.neutral", "Neutral"),
    PhraseRegister.POLITE: ("phrasebook.register.polite", "Polite"),
}


def register_badge(parent: tk.Widget, register: Optional[PhraseRegister]) -> Optional[tk.Label]:
    """A small colored pill — always shown alongside a phrase, never in a
    separate lesson nobody reads (§레지스터 배지 — 문법보다 먼저 실패하는 지점)."""
    if register is None:
        return None
    p = theme.PALETTE
    key, default = _REGISTER_LABEL[register]
    return tk.Label(
        parent, text=t(key, default).upper(), font=theme.font(7, "bold"),
        bg=p["surface_alt"], fg=p[_REGISTER_TOKEN.get(register, "text_muted")],
        padx=5, pady=1,
    )


def speak_phrase(text: str) -> None:
    """TTS listen icon — reuses the redo panel's worker-thread synth+playback
    rather than a second implementation."""
    from app.ui.redo_panel import speak
    speak(text)


def keep_expression(phrase: EverydayPhrase, source: str) -> None:
    """Add *phrase* to the learner's own collection (LOG-02's ``MyPhrasebook``),
    so it immediately shows up as a "Mine" source in Say It: Everyday (UI-04)."""
    import time
    from app.analysis import my_phrasebook
    from app.db import queries

    phrases = my_phrasebook.read(queries.get_setting(my_phrasebook.SETTING_KEY, "[]"))
    phrases = my_phrasebook.add(
        phrases,
        my_phrasebook.MyPhrase(en=phrase.en, source=source, added_at=int(time.time())),
    )
    queries.set_setting(my_phrasebook.SETTING_KEY, my_phrasebook.write(phrases))


def is_kept(phrase: EverydayPhrase) -> bool:
    from app.analysis import my_phrasebook
    from app.db import queries
    phrases = my_phrasebook.read(queries.get_setting(my_phrasebook.SETTING_KEY, "[]"))
    return my_phrasebook.contains(phrases, phrase.en)


def open_drill(parent: tk.Misc, phrases: Sequence[EverydayPhrase]) -> None:
    """Recap "Drill these →" — route straight into Say It: Everyday (UI-04)
    with only the unused phrases, skipping the topic picker (§액션)."""
    from app.analysis.everyday_phrasebook import EverydayPhraseCategory
    from app.ui.say_it_window import SayItWindow

    category = EverydayPhraseCategory(
        id="recap_unused", name=t("phrasebook.recap_drill", "Drill these →"),
        goal=None, phrases=tuple(phrases),
    )
    SayItWindow(parent, preselected_category=category)


# ── One phrase line — shared by the sheet's SENTENCE rows and the recap card ─

def _sentence_line(
    parent: tk.Widget,
    phrase: EverydayPhrase,
    *,
    on_use: Optional[Callable[[EverydayPhrase], None]],
    source: str,
) -> tk.Frame:
    p = theme.PALETTE
    row = tk.Frame(parent, bg=p["surface"])
    tk.Label(row, text=f"“{phrase.en}”", font=theme.font(10), bg=p["surface"],
              fg=p["text"], anchor="w", wraplength=420, justify=tk.LEFT).pack(
        anchor="w", fill=tk.X)
    if phrase.why:
        tk.Label(row, text=phrase.why, font=theme.font(8, "italic"), bg=p["surface"],
                  fg=p["text_muted"], anchor="w", wraplength=420, justify=tk.LEFT).pack(
            anchor="w", fill=tk.X, pady=(1, 0))

    actions = tk.Frame(row, bg=p["surface"])
    actions.pack(anchor="w", pady=(3, 0))
    ttk.Button(actions, text=t("phrasebook.listen", "🔊 Listen"), width=10,
               command=lambda: speak_phrase(phrase.en)).pack(side=tk.LEFT)

    kept_var = tk.BooleanVar(value=is_kept(phrase))

    def _keep() -> None:
        keep_expression(phrase, source)
        kept_var.set(True)
        keep_btn.config(
            text=t("phrasebook.kept", "✓ Kept"), state=tk.DISABLED)

    keep_btn = ttk.Button(
        actions,
        text=(t("phrasebook.kept", "✓ Kept") if kept_var.get()
              else t("phrasebook.keep", "★ Keep")),
        width=10, command=_keep, state=(tk.DISABLED if kept_var.get() else tk.NORMAL),
    )
    keep_btn.pack(side=tk.LEFT, padx=(4, 0))

    if on_use is not None:
        ttk.Button(actions, text=t("phrasebook.use", "Use ▶"), width=8,
                   command=lambda: on_use(phrase)).pack(side=tk.LEFT, padx=(4, 0))
    return row


# ── PhraseRow — one line inside the sheet, level-gated ──────────────────────

class PhraseRow(tk.Frame):
    """One phrase in the sheet. Never disappears once used — struck through
    instead (§PhraseRow: "사용된 줄도 사라지지 않고 체크 표시만 남는다"), the same
    "don't remove the evidence of progress" rule as Open Book's MustAskRow."""

    def __init__(
        self,
        parent: tk.Widget,
        phrase: EverydayPhrase,
        level: PhrasebookLevel,
        *,
        used: bool = False,
        on_use: Optional[Callable[[EverydayPhrase], None]] = None,
        source: str = "",
    ) -> None:
        p = theme.PALETTE
        super().__init__(parent, bg=p["surface"])
        self.phrase = phrase
        check = "✓" if used else "○"
        check_color = p["success"] if used else p["text_subtle"]

        head = tk.Frame(self, bg=p["surface"])
        head.pack(fill=tk.X, anchor="w")
        tk.Label(head, text=check, font=theme.font(9, "bold"), bg=p["surface"],
                  fg=check_color, width=2).pack(side=tk.LEFT)
        text_fg = p["text_muted"] if used else p["text"]
        func_font = theme.font(10, "overstrike") if used else theme.font(10)
        tk.Label(head, text=phrase.function or phrase.en, font=func_font,
                  bg=p["surface"], fg=text_fg, anchor="w", wraplength=360,
                  justify=tk.LEFT).pack(side=tk.LEFT, fill=tk.X, expand=True)
        badge = register_badge(head, phrase.register)
        if badge is not None:
            badge.pack(side=tk.RIGHT, padx=(4, 0))

        if phrase.gloss and level is PhrasebookLevel.FUNCTION:
            tk.Label(self, text=phrase.gloss, font=theme.font(8, "italic"),
                      bg=p["surface"], fg=p["text_muted"], anchor="w").pack(
                fill=tk.X, padx=(20, 0))

        if level.step >= PhrasebookLevel.SKELETON.step and level is not PhrasebookLevel.SENTENCE:
            tk.Label(self, text=phrase.skeleton, font=theme.font(9),
                      bg=p["surface_alt"], fg=p["text"], anchor="w", padx=6, pady=3,
                      wraplength=360, justify=tk.LEFT).pack(
                fill=tk.X, padx=(20, 0), pady=(2, 0))

        if level is PhrasebookLevel.SENTENCE:
            line = _sentence_line(self, phrase, on_use=on_use, source=source)
            line.pack(fill=tk.X, padx=(20, 0), pady=(2, 0))

        ttk.Separator(self).pack(fill=tk.X, pady=4)


# ── PhrasebookChip — control-row entry point ────────────────────────────────

class PhrasebookChip(tk.Label):
    """Label = "Phrasebook" [· Lv.N] [✓{used}] — the used count only appears
    once ≥1, since it is the one part of the chip reporting success rather
    than "help was available" (§B1)."""

    def __init__(self, parent: tk.Widget, on_click: Callable[[], None]) -> None:
        p = theme.PALETTE
        super().__init__(
            parent, text=t("phrasebook.chip", "💬 Phrasebook"), font=theme.font(9, "bold"),
            bg=p["brand_tint"], fg=p["primary"], padx=8, pady=4, cursor="hand2",
        )
        self._on_click = on_click
        self.bind("<Button-1>", lambda e: self._on_click())

    def set_state(self, level: PhrasebookLevel, used_count: int) -> None:
        text = t("phrasebook.chip", "💬 Phrasebook")
        if level.step > 0:
            text += f" · Lv.{level.step}"
        if used_count > 0:
            text += f" ✓{used_count}"
        self.config(text=text)


# ── PhrasebookSheet — the staged modal-equivalent panel ─────────────────────

class PhrasebookSheet(tk.Frame):
    """Non-modal by design (§데스크톱 구현 메모, same reasoning as Open Book):
    embed in a pane the learner can leave open beside the transcript rather
    than a Toplevel that would force a read-or-speak choice.
    """

    def __init__(
        self,
        parent: tk.Widget,
        card: PhrasebookCard,
        *,
        on_use: Optional[Callable[[EverydayPhrase], None]] = None,
        on_level_changed: Optional[Callable[[PhrasebookLevel], None]] = None,
        on_close: Optional[Callable[[], None]] = None,
        source: str = "",
    ) -> None:
        p = theme.PALETTE
        super().__init__(parent, bg=p["surface"], highlightthickness=1,
                         highlightbackground=p["border"])
        self._card = card
        self._level = PhrasebookLevel.HIDDEN
        self._used_ids: frozenset[str] = frozenset()
        self._on_use = on_use
        self._on_level_changed = on_level_changed
        self._on_close = on_close
        self._source = source

        header = tk.Frame(self, bg=p["surface"])
        header.pack(fill=tk.X, padx=8, pady=(6, 0))
        tk.Label(header, text=card.title or t("phrasebook.title", "Phrasebook"),
                  font=theme.font(10, "bold"), bg=p["surface"], fg=p["text"]).pack(
            side=tk.LEFT)
        close_btn = tk.Label(header, text="✕", font=theme.font(9), bg=p["surface"],
                              fg=p["text_muted"], cursor="hand2")
        close_btn.pack(side=tk.RIGHT)
        close_btn.bind("<Button-1>", lambda e: self._close())

        self._body = tk.Frame(self, bg=p["surface"])
        self._body.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 0))

        footer = tk.Frame(self, bg=p["surface"])
        footer.pack(fill=tk.X, padx=8, pady=6)
        self._reveal_btn = ttk.Button(footer, text="", command=self._reveal_next)
        self._reveal_btn.pack(side=tk.LEFT)

        self._render()

    def set_used_ids(self, used_ids: frozenset) -> None:
        self._used_ids = frozenset(used_ids)
        self._render()

    def used_count(self) -> int:
        return sum(1 for p in self._card.entries if p.id in self._used_ids)

    @property
    def level(self) -> PhrasebookLevel:
        return self._level

    def _close(self) -> None:
        if self._on_close:
            self._on_close()

    def _reveal_next(self) -> None:
        nxt = self._card.next_level(self._level)
        if nxt is None:
            return
        self._level = nxt
        if self._on_level_changed:
            self._on_level_changed(self._level)
        self._render()

    _REVEAL_LABELS = {
        PhrasebookLevel.HIDDEN: ("phrasebook.reveal_function", "Show what you can say"),
        PhrasebookLevel.FUNCTION: ("phrasebook.reveal_skeleton", "Show word frames"),
        PhrasebookLevel.SKELETON: ("phrasebook.reveal_sentence", "Show full sentences"),
    }

    def _render(self) -> None:
        p = theme.PALETTE
        for child in self._body.winfo_children():
            child.destroy()

        if self._level is PhrasebookLevel.HIDDEN:
            tk.Label(self._body, text=t(
                "phrasebook.hidden_intro",
                "Stuck for words? Reveal what you can say, one step at a time."),
                font=theme.font(9), bg=p["surface"], fg=p["text_muted"],
                wraplength=380, justify=tk.LEFT, anchor="w").pack(fill=tk.X, pady=6)
        else:
            scene = self._card.scene_entries
            bank = self._card.function_entries
            if scene:
                tk.Label(self._body, text=t("phrasebook.scene_label", "For this conversation"),
                          font=theme.font(8, "bold"), bg=p["surface"], fg=p["text_muted"],
                          anchor="w").pack(fill=tk.X, pady=(4, 2))
                for phrase in scene:
                    PhraseRow(self._body, phrase, self._level,
                              used=phrase.id in self._used_ids,
                              on_use=self._on_use, source=self._source).pack(fill=tk.X)
            if bank:
                tk.Label(self._body, text=t("phrasebook.bank_label", "General expressions"),
                          font=theme.font(8, "bold"), bg=p["surface"], fg=p["text_muted"],
                          anchor="w").pack(fill=tk.X, pady=(6, 2))
                for phrase in bank:
                    PhraseRow(self._body, phrase, self._level,
                              used=phrase.id in self._used_ids,
                              on_use=self._on_use, source=self._source).pack(fill=tk.X)

        nxt = self._card.next_level(self._level)
        if nxt is not None:
            key, default = self._REVEAL_LABELS[self._level]
            self._reveal_btn.config(text=t(key, default))
            self._reveal_btn.pack(side=tk.LEFT)
        else:
            self._reveal_btn.pack_forget()


# ── ScenePhrasesCard — pre-session preview, collapsed, capped at 3 ──────────

class ScenePhrasesCard(tk.Frame):
    """Shown before a Survival/Lounge session starts. Collapsed by default and
    hard-capped at :data:`everyday_phrasebook.PREVIEW_MAX` — a start screen that
    opens with ten model sentences is read once and remembered as none (§B3).
    """

    def __init__(
        self,
        parent: tk.Widget,
        phrases: Sequence[EverydayPhrase],
        *,
        on_opened: Optional[Callable[[], None]] = None,
    ) -> None:
        p = theme.PALETTE
        super().__init__(parent, bg=p["info_bg"], highlightthickness=1,
                         highlightbackground=p["border"])
        self._phrases = list(phrases)
        self._on_opened = on_opened
        self._opened = False
        self._reveal_state: dict[str, bool] = {}

        self._header = tk.Label(
            self, text=t("phrasebook.preview_header",
                          "▸ A few things you can say ({n})", n=len(self._phrases)),
            font=theme.font(9, "bold"), bg=p["info_bg"], fg=p["info_ink"],
            cursor="hand2", anchor="w", padx=8, pady=6,
        )
        self._header.pack(fill=tk.X)
        self._header.bind("<Button-1>", lambda e: self._toggle())

        self._body = tk.Frame(self, bg=p["info_bg"])

    def _toggle(self) -> None:
        p = theme.PALETTE
        self._opened = not self._opened
        if self._opened:
            if self._on_opened:
                self._on_opened()
            self._header.config(text=t(
                "phrasebook.preview_header_open", "▾ A few things you can say ({n})",
                n=len(self._phrases)))
            self._body.pack(fill=tk.X, padx=8, pady=(0, 6))
            self._render_body()
        else:
            self._header.config(text=t(
                "phrasebook.preview_header", "▸ A few things you can say ({n})",
                n=len(self._phrases)))
            self._body.pack_forget()

    def _render_body(self) -> None:
        p = theme.PALETTE
        for child in self._body.winfo_children():
            child.destroy()
        for phrase in self._phrases:
            row = tk.Frame(self._body, bg=p["info_bg"])
            row.pack(fill=tk.X, pady=1)
            line = tk.Label(
                row, text=phrase.function or phrase.en, font=theme.font(9),
                bg=p["info_bg"], fg=p["text"], anchor="w", cursor="hand2",
                wraplength=360, justify=tk.LEFT,
            )
            line.pack(side=tk.LEFT, fill=tk.X, expand=True)
            badge = register_badge(row, phrase.register)
            if badge is not None:
                badge.pack(side=tk.RIGHT)
            line.bind("<Button-1>", lambda e, ph=phrase, w=line: self._reveal_sentence(ph, w))

    def _reveal_sentence(self, phrase: EverydayPhrase, label: tk.Label) -> None:
        if self._reveal_state.get(phrase.id):
            return
        self._reveal_state[phrase.id] = True
        label.config(text=f"“{phrase.en}”", font=theme.font(9, "italic"))


# ── PhrasebookRecapCard — post-session, success first ───────────────────────

class PhrasebookRecapCard(tk.Frame):
    """Feedback-screen recap (§B4). Leads with what was used; unused lines are
    "next to drill", never "missed" — matches Open Book's OpenBookUsedBadge
    framing (a record, not a penalty)."""

    def __init__(
        self,
        parent: tk.Widget,
        offered: Sequence[EverydayPhrase],
        used_en: Sequence[str],
        *,
        on_drill_unused: Optional[Callable[[Sequence[EverydayPhrase]], None]] = None,
        source: str = "",
    ) -> None:
        from app.analysis import error_identity

        p = theme.PALETTE
        super().__init__(parent, bg=p["surface"], highlightthickness=1,
                         highlightbackground=p["border"])
        used_ids = {error_identity.normalize(en) for en in used_en}
        used = [ph for ph in offered if ph.id in used_ids]
        unused = [ph for ph in offered if ph.id not in used_ids]

        tk.Label(self, text=t("phrasebook.recap_title", "💬 Phrasebook this session"),
                  font=theme.font(10, "bold"), bg=p["surface"], fg=p["text"],
                  anchor="w").pack(fill=tk.X, padx=10, pady=(8, 4))

        if used:
            tk.Label(self, text=t("phrasebook.recap_used", "You used {n} of {total}",
                                   n=len(used), total=len(offered)),
                      font=theme.font(9, "bold"), bg=p["surface"], fg=p["success"],
                      anchor="w").pack(fill=tk.X, padx=10)
            for phrase in used:
                tk.Label(self, text=f"✓ {phrase.en}", font=theme.font(9),
                          bg=p["surface"], fg=p["text"], anchor="w", wraplength=420,
                          justify=tk.LEFT).pack(fill=tk.X, padx=16, pady=1)
        else:
            tk.Label(self, text=t("phrasebook.recap_none_used", "No phrases used yet — that's okay."),
                      font=theme.font(9), bg=p["surface"], fg=p["text_muted"],
                      anchor="w").pack(fill=tk.X, padx=10)

        if unused:
            tk.Label(self, text=t("phrasebook.recap_next", "Next time you could try:"),
                      font=theme.font(9, "bold"), bg=p["surface"], fg=p["text_muted"],
                      anchor="w").pack(fill=tk.X, padx=10, pady=(6, 0))
            for phrase in unused[:5]:
                tk.Label(self, text=f"· {phrase.en}", font=theme.font(9),
                          bg=p["surface"], fg=p["text_muted"], anchor="w", wraplength=420,
                          justify=tk.LEFT).pack(fill=tk.X, padx=16, pady=1)
            if on_drill_unused is not None:
                ttk.Button(
                    self, text=t("phrasebook.recap_drill", "Drill these →"),
                    command=lambda: on_drill_unused(unused),
                ).pack(anchor="w", padx=10, pady=(4, 8))
            else:
                tk.Frame(self, bg=p["surface"], height=6).pack()
        else:
            tk.Frame(self, bg=p["surface"], height=8).pack()
