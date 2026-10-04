"""UI-02 — Open Book's shared widgets (chip, sheet, HUD strip, briefing
dialog, post-session badge).

Port of Android ``ui/screens/OpenBookSheet.kt``. The engine
(``app/analysis/open_book_engine.py``, LOG-01) is already complete — this
module is display only, the same split as ``phrasebook_widgets.py`` sits over
``everyday_phrasebook.py`` for UI-03.

**Full replacement of the desktop's old "Open-book" panel (v1).** v1 revealed
the patient's own hidden history (HPI/ICE/PMH/social history/reference SOAP) —
i.e. it removed the history-taking exercise itself. v2 only ever reveals the
diagnosis and the question list that diagnosis obliges, so the *clinical* load
is gone but asking-in-English is still the thing being practised. See
``docs/parity/specs/UI-02.md`` §핵심 판단 for the maintainer decision to replace
rather than keep both.

Non-modal by design (§데스크톱 구현 메모, same reasoning as Open Book's Android
motivation for the pinned HUD strip): a modal answer sheet on a live
conversation forces a "read or speak" choice that Android users solved by
opening and closing the sheet before every question. The desktop port skips
straight to the non-modal panel embedded in the encounter's aids column.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Mapping, Optional, Sequence

from app.analysis.coverage_signals import CoverageEvidence
from app.analysis.open_book_engine import (
    ClosingLevel,
    ClosingLine,
    ClosingMove,
    OpenBookAidsUsed,
    OpenBookAsk,
    OpenBookCard,
    OpenBookClosing,
    OpenBookLevel,
)
from app.i18n import t
from app.ui import theme

_CLOSING_MOVE_LABEL = {
    ClosingMove.EXPLAIN: ("openbook.closing.move.explain", "Explain"),
    ClosingMove.PLAN: ("openbook.closing.move.plan", "Plan"),
    ClosingMove.SAFETY_NET: ("openbook.closing.move.safety_net", "Safety net"),
    ClosingMove.TEACH_BACK: ("openbook.closing.move.teach_back", "Teach-back"),
}
_CLOSING_MOVE_POINT = {
    ClosingMove.EXPLAIN: ("openbook.closing.point.explain",
                          "Name the problem, then say what it means in plain words."),
    ClosingMove.PLAN: ("openbook.closing.point.plan",
                       "One concrete next step, and what it will tell you."),
    ClosingMove.SAFETY_NET: ("openbook.closing.point.safety_net",
                             "What would make this urgent, and exactly what to do about it."),
    ClosingMove.TEACH_BACK: ("openbook.closing.point.teach_back",
                             "Hand the explaining back to the patient to check it landed."),
}

_REVEAL_LABEL = {
    OpenBookLevel.SHORTLIST: ("openbook.reveal.shortlist", "Show candidate diagnoses"),
    OpenBookLevel.DIAGNOSIS: ("openbook.reveal.diagnosis", "Reveal the diagnosis"),
    OpenBookLevel.CHECKLIST: ("openbook.reveal.checklist", "Show what to ask"),
    OpenBookLevel.SCRIPT: ("openbook.reveal.script", "Show model questions"),
}
_CLOSING_REVEAL_LABEL = {
    ClosingLevel.FRAME: ("openbook.closing.reveal.frame", "Show the closing moves"),
    ClosingLevel.SCRIPT: ("openbook.closing.reveal.script", "Show model closing sentences"),
}


def speak_phrase(text_to_speak: str) -> None:
    """TTS listen icon — reuses the redo panel's worker-thread synth+playback
    rather than a second implementation (same helper phrasebook_widgets uses)."""
    from app.ui.redo_panel import speak
    speak(text_to_speak)


# ── LevelHeader — "① Title" ─────────────────────────────────────────────────

def _level_header(parent: tk.Widget, step: int, title: str) -> tk.Frame:
    p = theme.PALETTE
    row = tk.Frame(parent, bg=p["surface"])
    tk.Label(row, text=str(step), font=theme.font(9, "bold"), bg=p["accent"],
              fg=p["on_accent"], width=2).pack(side=tk.LEFT)
    tk.Label(row, text=title, font=theme.font(10, "bold"), bg=p["surface"],
              fg=p["text"], anchor="w").pack(side=tk.LEFT, padx=(6, 0))
    return row


# ── MustAskRow — one checklist line, ticked but never removed ──────────────

class MustAskRow(tk.Frame):
    """Ticked rows stay visible and struck through rather than disappearing —
    the list doubles as the record of what the learner has covered, and a
    shrinking list would take that reassurance away exactly when it matters
    most (§표시 정보 · 레벨3)."""

    def __init__(
        self,
        parent: tk.Widget,
        ask: OpenBookAsk,
        *,
        met: bool,
        show_script: bool,
        on_listen: Callable[[str], None],
        on_use_phrase: Callable[[str], None],
    ) -> None:
        p = theme.PALETTE
        super().__init__(parent, bg=p["surface_alt"] if not met else p["surface"])
        check = "☑" if met else "☐"  # ☑ / ☐
        check_color = p["success"] if met else p["text_subtle"]

        head = tk.Frame(self, bg=self["bg"])
        head.pack(fill=tk.X, anchor="w", padx=8, pady=(6, 0))
        tk.Label(head, text=check, font=theme.font(10), bg=self["bg"],
                  fg=check_color, width=2).pack(side=tk.LEFT)
        text_fg = p["text_muted"] if met else p["text"]
        font_ = theme.font(10, "overstrike") if met else theme.font(10)
        tk.Label(head, text=ask.objective, font=font_, bg=self["bg"], fg=text_fg,
                  anchor="w", wraplength=360, justify=tk.LEFT).pack(
            side=tk.LEFT, fill=tk.X, expand=True)

        say = ask.say
        if show_script and say:
            line = tk.Frame(self, bg=self["bg"])
            line.pack(fill=tk.X, padx=(28, 8), pady=(2, 6))
            tk.Label(line, text=f"“{say}”", font=theme.font(10, "bold"),
                      bg=self["bg"], fg=p["primary"], anchor="w", wraplength=340,
                      justify=tk.LEFT).pack(side=tk.LEFT, fill=tk.X, expand=True)
            ttk.Button(line, text=t("openbook.listen", "\U0001f50a"), width=3,
                       command=lambda: on_listen(say)).pack(side=tk.LEFT, padx=(4, 0))
            # A frame line still carrying a blank must never be dropped into the
            # typed box (§액션 — "___"를 환자에게 보내는 사고 방지). A must-ask
            # sentence never has a blank, but the guard is kept symmetric with
            # ClosingLineRow so the two never drift apart.
            if "___" not in say:
                actions = tk.Frame(self, bg=self["bg"])
                actions.pack(fill=tk.X, padx=(28, 8), pady=(0, 6))
                ttk.Button(actions, text=t("openbook.use_phrase", "Use ▶"), width=10,
                           command=lambda: on_use_phrase(say)).pack(side=tk.LEFT)
        else:
            tk.Frame(self, bg=self["bg"], height=4).pack()


# ── ClosingLineRow / ClosingSection — the four-move closing ladder ─────────

def _closing_line_row(
    parent: tk.Widget,
    line: ClosingLine,
    *,
    show_script: bool,
    on_listen: Callable[[str], None],
    on_use_phrase: Callable[[str], None],
) -> tk.Frame:
    p = theme.PALETTE
    row = tk.Frame(parent, bg=parent["bg"])
    if line.point:
        tk.Label(row, text=f"→ {line.point}", font=theme.font(9), bg=parent["bg"],
                  fg=p["text"], anchor="w", wraplength=340, justify=tk.LEFT).pack(
            fill=tk.X, anchor="w")
    if line.chart_note:
        note = tk.Frame(row, bg=p["danger_container"])
        note.pack(fill=tk.X, pady=(2, 0))
        tk.Label(note, text=t("openbook.closing.chart_label", "CHART NOTE — don't say this to the patient"),
                  font=theme.font(7, "bold"), bg=p["danger_container"], fg=p["danger_strong"],
                  anchor="w").pack(fill=tk.X, padx=6, pady=(4, 0))
        tk.Label(note, text=line.chart_note, font=theme.font(9), bg=p["danger_container"],
                  fg=p["text"], anchor="w", wraplength=320, justify=tk.LEFT).pack(
            fill=tk.X, padx=6, pady=(0, 4))
    if show_script:
        say_row = tk.Frame(row, bg=parent["bg"])
        say_row.pack(fill=tk.X, pady=(2, 0))
        tk.Label(say_row, text=f"“{line.say}”", font=theme.font(10, "bold"),
                  bg=parent["bg"], fg=p["primary"], anchor="w", wraplength=320,
                  justify=tk.LEFT).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(say_row, text=t("openbook.listen", "\U0001f50a"), width=3,
                   command=lambda: on_listen(line.say)).pack(side=tk.LEFT, padx=(4, 0))
        # §데스크톱 구현 메모 same guard: a FRAME line still has a "___" blank in
        # it, so "Use" must not appear until the SCRIPT line replaces it.
        if not line.has_blank:
            ttk.Button(row, text=t("openbook.use_phrase", "Use ▶"), width=10,
                       command=lambda: on_use_phrase(line.say)).pack(anchor="e", pady=(2, 0))
    return row


def _closing_section(
    parent: tk.Widget,
    closing: OpenBookClosing,
    closing_level: ClosingLevel,
    *,
    on_listen: Callable[[str], None],
    on_use_phrase: Callable[[str], None],
) -> tk.Frame:
    p = theme.PALETTE
    section = tk.Frame(parent, bg=p["surface"])
    tk.Label(section, text=t("openbook.closing.title", "\U0001fa7a Closing the consultation"),
              font=theme.font(10, "bold"), bg=p["surface"], fg=p["text"], anchor="w").pack(
        fill=tk.X, anchor="w")
    tk.Label(
        section,
        text=(t("openbook.closing.intro",
                "Every closing makes the same four moves. Try your own words first.")
              if closing_level is ClosingLevel.HIDDEN else
              t("openbook.closing.body",
                "The same four moves, every time — that's the part that transfers.")),
        font=theme.font(9), bg=p["surface"], fg=p["text_muted"], anchor="w",
        wraplength=380, justify=tk.LEFT,
    ).pack(fill=tk.X, anchor="w", pady=(2, 4))

    if closing_level is ClosingLevel.HIDDEN:
        return section

    for index, move in enumerate(closing.moves, start=1):
        card = tk.Frame(section, bg=p["surface_alt"], highlightthickness=1,
                         highlightbackground=p["border"])
        card.pack(fill=tk.X, pady=(0, 6))
        head = tk.Frame(card, bg=p["surface_alt"])
        head.pack(fill=tk.X, padx=8, pady=(6, 0))
        tk.Label(head, text=str(index), font=theme.font(9, "bold"), bg=p["purple"],
                  fg="#ffffff", width=2).pack(side=tk.LEFT)
        key, default = _CLOSING_MOVE_LABEL[move]
        tk.Label(head, text=t(key, default), font=theme.font(10, "bold"), bg=p["surface_alt"],
                  fg=p["text"], anchor="w").pack(side=tk.LEFT, padx=(6, 0))
        pkey, pdefault = _CLOSING_MOVE_POINT[move]
        tk.Label(card, text=t(pkey, pdefault), font=theme.font(9), bg=p["surface_alt"],
                  fg=p["text_muted"], anchor="w", wraplength=360, justify=tk.LEFT).pack(
            fill=tk.X, padx=8, pady=(2, 4))
        for line in closing.lines_for(move):
            row = _closing_line_row(
                card, line, show_script=closing_level.step >= ClosingLevel.SCRIPT.step,
                on_listen=on_listen, on_use_phrase=on_use_phrase)
            row.pack(fill=tk.X, padx=8, pady=(0, 6))
    return section


# ── OpenBookChip / OpenBookPhrasesChip — control-row entry points ──────────

class OpenBookChip(tk.Label):
    """Label = "Open Book" [· Lv.N] / "Case notes" once briefed (§진입점)."""

    def __init__(self, parent: tk.Widget, on_click: Callable[[], None]) -> None:
        p = theme.PALETTE
        super().__init__(
            parent, text=t("openbook.chip", "\U0001f4d6 Open Book"), font=theme.font(9, "bold"),
            bg=p["brand_tint"], fg=p["accent_hover"], padx=8, pady=4, cursor="hand2",
        )
        self._on_click = on_click
        self.bind("<Button-1>", lambda e: self._on_click())

    def set_state(self, level: OpenBookLevel, briefed: bool) -> None:
        if level is not OpenBookLevel.HIDDEN:
            text = t("openbook.chip", "\U0001f4d6 Open Book") + f" · Lv.{level.step}"
        elif briefed:
            text = t("openbook.chip_case_notes", "\U0001f4d6 Case notes")
        else:
            text = t("openbook.chip", "\U0001f4d6 Open Book")
        self.config(text=text)


class OpenBookPhrasesChip(tk.Label):
    """A direct route to model wording, kept beside the case-notes chip
    during a briefed visit (§진입점)."""

    def __init__(self, parent: tk.Widget, on_click: Callable[[], None]) -> None:
        p = theme.PALETTE
        super().__init__(
            parent, text=t("openbook.phrases_chip", "\U0001f50a Phrases"), font=theme.font(9, "bold"),
            bg=p["brand_tint"], fg=p["accent_hover"], padx=8, pady=4, cursor="hand2",
        )
        self.bind("<Button-1>", lambda e: on_click())


# ── OpenBookSheet — the staged, non-modal panel ─────────────────────────────

class OpenBookSheet(tk.Frame):
    """The main staged answer sheet. Non-modal (§데스크톱 구현 메모): embedded in
    the encounter's aids column rather than a blocking Toplevel, so the
    conversation is never forced into a read-or-speak choice."""

    def __init__(
        self,
        parent: tk.Widget,
        card: OpenBookCard,
        *,
        level: OpenBookLevel,
        closing_level: ClosingLevel,
        coverage: Mapping[str, CoverageEvidence],
        previous_level: Optional[int],
        mic_held: bool,
        mic_available: bool,
        briefed: bool,
        on_reveal: Callable[[OpenBookLevel], None],
        on_reveal_closing: Callable[[ClosingLevel], None],
        on_release_mic: Callable[[], None],
        on_listen: Callable[[str], None],
        on_use_phrase: Callable[[str], None],
        on_dismiss: Callable[[], None],
        initial_phrases: bool = False,
    ) -> None:
        p = theme.PALETTE
        super().__init__(parent, bg=p["surface"], highlightthickness=1,
                         highlightbackground=p["border"])
        self._card = card
        self._level = level
        self._closing_level = closing_level
        self._coverage: Mapping[str, CoverageEvidence] = coverage
        self._previous_level = previous_level
        self._mic_held = mic_held
        self._mic_available = mic_available
        self._briefed = briefed
        self._on_reveal = on_reveal
        self._on_reveal_closing = on_reveal_closing
        self._on_release_mic = on_release_mic
        self._on_listen = on_listen
        self._on_use_phrase = on_use_phrase
        self._on_dismiss = on_dismiss
        self._showing_phrases = initial_phrases

        self._header_label = tk.Label(self, font=theme.font(11, "bold"), bg=p["surface"], fg=p["text"])
        self._body = tk.Frame(self, bg=p["surface"])
        self._body.pack(fill=tk.BOTH, expand=True, padx=10, pady=(4, 0))
        self._render()

    # ── external state pushes (mixin calls these on every relevant change) ──

    def set_level(self, level: OpenBookLevel) -> None:
        self._level = level
        self._render()

    def set_closing_level(self, level: ClosingLevel) -> None:
        self._closing_level = level
        self._render()

    def set_coverage(self, coverage: Mapping[str, CoverageEvidence]) -> None:
        self._coverage = coverage
        self._render()

    def set_mic_held(self, held: bool) -> None:
        self._mic_held = held
        self._render()

    def set_showing_phrases(self, showing: bool) -> None:
        self._showing_phrases = showing
        self._render()

    @property
    def level(self) -> OpenBookLevel:
        return self._level

    @property
    def closing_level(self) -> ClosingLevel:
        return self._closing_level

    # ── rendering ────────────────────────────────────────────────────────────

    def _visible_level(self) -> OpenBookLevel:
        # A pre-visit preview already revealed the diagnosis/checklist; keep
        # that separate from the optional in-visit phrase view (§OpenBookSheet).
        if self._briefed and self._level.step < OpenBookLevel.CHECKLIST.step:
            return OpenBookLevel.CHECKLIST
        return self._level

    def _render(self) -> None:
        p = theme.PALETTE
        for child in self._body.winfo_children():
            child.destroy()
        self._header_label.pack_forget()

        visible = self._visible_level()
        showing_phrases = self._showing_phrases

        header = tk.Frame(self._body, bg=p["surface"])
        header.pack(fill=tk.X, pady=(4, 6))
        title = (t("openbook.phrases_header", "Phrases") if showing_phrases
                 else t("openbook.case_notes", "Case notes") if (self._briefed and self._level is OpenBookLevel.HIDDEN)
                 else t("openbook.title", "\U0001f4d6 Open Book"))
        tk.Label(header, text=title, font=theme.font(11, "bold"), bg=p["surface"],
                  fg=p["text"], anchor="w").pack(side=tk.LEFT, fill=tk.X, expand=True)
        if self._briefed and any(a.say for a in self._card.must_ask):
            ttk.Button(
                header, text=(t("openbook.case_notes", "Case notes") if showing_phrases
                              else t("openbook.open_phrases", "Open phrases")),
                command=lambda: self.set_showing_phrases(not showing_phrases),
            ).pack(side=tk.RIGHT)
        close_btn = tk.Label(header, text="✕", font=theme.font(10), bg=p["surface"],
                              fg=p["text_muted"], cursor="hand2")
        close_btn.pack(side=tk.RIGHT, padx=(0, 8))
        close_btn.bind("<Button-1>", lambda e: self._on_dismiss())

        # Mic mute timeout warning — named outright (§표시 정보 2) with the way
        # out right there, because an unmute button buried in Preferences is
        # what taught Android users to close-unmute-reopen per question.
        if self._mic_held and self._mic_available:
            warn = tk.Frame(self._body, bg=p["danger_container"])
            warn.pack(fill=tk.X, pady=(0, 6))
            tk.Label(warn, text=t("openbook.timeout", "\U0001f507 Your mic is muted while this sheet is open."),
                      font=theme.font(9), bg=p["danger_container"], fg=p["danger_strong"],
                      anchor="w", wraplength=280, justify=tk.LEFT).pack(
                side=tk.LEFT, fill=tk.X, expand=True, padx=6, pady=4)
            ttk.Button(warn, text=t("openbook.unmute", "\U0001f3a4 Unmute"),
                       command=self._on_release_mic).pack(side=tk.RIGHT, padx=6)

        if showing_phrases:
            self._render_phrases()
        else:
            self._render_case_notes(visible)

        if not showing_phrases and not self._briefed:
            nxt = self._card.next_level(visible)
            if nxt is not None:
                key, default = _REVEAL_LABEL[nxt]
                ttk.Button(self._body, text=t(key, default),
                           command=lambda: self._on_reveal(nxt)).pack(fill=tk.X, pady=(4, 8))

            closing = self._card.closing
            if closing is not None and closing.lines:
                ttk.Separator(self._body).pack(fill=tk.X, pady=(2, 8))
                section = _closing_section(
                    self._body, closing, self._closing_level,
                    on_listen=self._on_listen, on_use_phrase=self._on_use_phrase)
                section.pack(fill=tk.X)
                nxt_closing = self._card.next_closing_level(self._closing_level)
                if nxt_closing is not None:
                    ckey, cdefault = _CLOSING_REVEAL_LABEL[nxt_closing]
                    ttk.Button(self._body, text=t(ckey, cdefault),
                               command=lambda: self._on_reveal_closing(nxt_closing)).pack(
                        fill=tk.X, pady=(4, 8))

        ttk.Separator(self._body).pack(fill=tk.X, pady=(4, 4))
        ttk.Button(self._body, text=t("openbook.close", "Close"),
                   command=self._on_dismiss).pack(fill=tk.X)
        tk.Label(self._body, text=t(
            "openbook.disclaimer",
            "Open Book gives you the clinical answer so you can focus on saying it in English. "
            "Using it is never penalized."),
            font=theme.font(7, "italic"), bg=p["surface"], fg=p["text_subtle"],
            anchor="w", wraplength=380, justify=tk.LEFT).pack(fill=tk.X, pady=(4, 8))

    def _render_case_notes(self, visible: OpenBookLevel) -> None:
        p = theme.PALETTE
        card = self._card

        if visible is OpenBookLevel.HIDDEN:
            tk.Label(self._body, text=t("openbook.intro",
                     "Stuck on what this patient has? Reveal the diagnosis and what it obliges you "
                     "to ask, one step at a time."),
                     font=theme.font(9), bg=p["surface"], fg=p["text_muted"], anchor="w",
                     wraplength=380, justify=tk.LEFT).pack(fill=tk.X, pady=(0, 6))
            if self._previous_level:
                note = tk.Frame(self._body, bg=p["brand_tint"])
                note.pack(fill=tk.X, pady=(0, 6))
                tk.Label(note, text=t(
                    "openbook.previous",
                    "Last time in this specialty you only needed level {n}.",
                    n=self._previous_level),
                    font=theme.font(9), bg=p["brand_tint"], fg=p["text"], anchor="w",
                    wraplength=360, justify=tk.LEFT).pack(fill=tk.X, padx=10, pady=8)
            return

        if visible.step >= OpenBookLevel.SHORTLIST.step and visible.step < OpenBookLevel.DIAGNOSIS.step:
            _level_header(self._body, 1, t("openbook.level1.title", "Candidate diagnoses")).pack(
                fill=tk.X, anchor="w", pady=(0, 4))
            tk.Label(self._body, text=t("openbook.level1.body", "One of these is right. Which fits best?"),
                      font=theme.font(9), bg=p["surface"], fg=p["text_muted"], anchor="w").pack(
                fill=tk.X, pady=(0, 4))
            for candidate in card.shortlist:
                tk.Label(self._body, text=f"◇  {candidate}", font=theme.font(10),
                          bg=p["surface_alt"], fg=p["text"], anchor="w", padx=8, pady=6).pack(
                    fill=tk.X, pady=2)

        if visible.step >= OpenBookLevel.DIAGNOSIS.step:
            _level_header(self._body, 2, t("openbook.level2.title", "Diagnosis")).pack(
                fill=tk.X, anchor="w", pady=(6, 4))
            diag = tk.Frame(self._body, bg=p["brand_tint"])
            diag.pack(fill=tk.X, pady=(0, 4))
            tk.Label(diag, text=card.diagnosis, font=theme.font(11, "bold"), bg=p["brand_tint"],
                      fg=p["text"], anchor="w", wraplength=340, justify=tk.LEFT).pack(
                fill=tk.X, padx=10, pady=(8, 0))
            if card.one_liner:
                tk.Label(diag, text=card.one_liner, font=theme.font(9), bg=p["brand_tint"],
                          fg=p["text_muted"], anchor="w", wraplength=340, justify=tk.LEFT).pack(
                    fill=tk.X, padx=10, pady=(2, 8))
            else:
                tk.Frame(diag, bg=p["brand_tint"], height=8).pack()

        if visible.step >= OpenBookLevel.CHECKLIST.step and card.must_ask:
            _level_header(self._body, 3, t("openbook.level3.title", "What to ask")).pack(
                fill=tk.X, anchor="w", pady=(6, 4))
            tk.Label(self._body, text=t("openbook.level3.body",
                     "Checks itself off as you ask — nothing here is graded."),
                     font=theme.font(9), bg=p["surface"], fg=p["text_muted"], anchor="w").pack(
                fill=tk.X, pady=(0, 4))
            show_script = visible.step >= OpenBookLevel.SCRIPT.step
            for ask in card.must_ask:
                evidence = self._coverage.get(ask.objective)
                met = bool(getattr(evidence, "is_met", False))
                MustAskRow(self._body, ask, met=met, show_script=show_script,
                           on_listen=self._on_listen, on_use_phrase=self._on_use_phrase).pack(
                    fill=tk.X, pady=1)
            if card.red_flags:
                flags = tk.Frame(self._body, bg=p["danger_container"])
                flags.pack(fill=tk.X, pady=(6, 0))
                head = tk.Frame(flags, bg=p["danger_container"])
                head.pack(fill=tk.X, padx=8, pady=(6, 0))
                tk.Label(head, text=t("openbook.red_flags", "⚠ Red flags"),
                          font=theme.font(9, "bold"), bg=p["danger_container"],
                          fg=p["danger_strong"]).pack(side=tk.LEFT)
                for flag in card.red_flags:
                    tk.Label(flags, text=f"• {flag}", font=theme.font(9),
                              bg=p["danger_container"], fg=p["text"], anchor="w",
                              wraplength=340, justify=tk.LEFT).pack(fill=tk.X, padx=8, pady=1)
                tk.Frame(flags, bg=p["danger_container"], height=6).pack()

        if visible.step >= OpenBookLevel.DIAGNOSIS.step and not card.must_ask:
            # A case shipping no checklist stops at the diagnosis. Saying so
            # beats a disabled button or a suspiciously empty checklist that
            # reads as "you've already asked everything" (§빈/로딩/에러).
            tk.Label(self._body, text=t("openbook.no_checklist", "This case has no checklist to reveal."),
                      font=theme.font(9), bg=p["surface"], fg=p["text_muted"], anchor="w").pack(
                fill=tk.X, pady=(4, 0))

    def _render_phrases(self) -> None:
        p = theme.PALETTE
        card = self._card
        sample = [a for a in card.must_ask if a.say]
        tk.Label(self._body, text=t("openbook.phrases_title", "Useful wording for this conversation"),
                  font=theme.font(10, "bold"), bg=p["surface"], fg=p["text"], anchor="w").pack(
            fill=tk.X, pady=(0, 2))
        tk.Label(self._body, text=t("openbook.phrases_body",
                 "Use these as a starting point. Say them as written, or make them your own."),
                 font=theme.font(9), bg=p["surface"], fg=p["text_muted"], anchor="w",
                 wraplength=380, justify=tk.LEFT).pack(fill=tk.X, pady=(0, 6))
        if not sample:
            tk.Label(self._body, text=t("openbook.no_sample_questions", "This case has no sample questions yet."),
                      font=theme.font(9), bg=p["surface"], fg=p["text_muted"], anchor="w").pack(fill=tk.X)
            return
        for ask in sample:
            evidence = self._coverage.get(ask.objective)
            met = bool(getattr(evidence, "is_met", False))
            MustAskRow(self._body, ask, met=met, show_script=True,
                       on_listen=self._on_listen, on_use_phrase=self._on_use_phrase).pack(
                fill=tk.X, pady=1)


# ── OpenBookHudStrip — pinned progress readout once the sheet has been closed

class OpenBookHudStrip(tk.Frame):
    """One-line "{met}/{total} + next question" strip that survives closing
    the sheet (§OpenBookHudStrip). A readout, not a second checklist —
    tapping reopens the full sheet."""

    def __init__(
        self,
        parent: tk.Widget,
        card: OpenBookCard,
        coverage: Mapping[str, CoverageEvidence],
        closing_level: ClosingLevel,
        *,
        on_open: Callable[[], None],
        on_unpin: Callable[[], None],
    ) -> None:
        p = theme.PALETTE
        met = sum(1 for a in card.must_ask if getattr(coverage.get(a.objective), "is_met", False))
        total = len(card.must_ask)
        next_ask = next(
            (a for a in card.must_ask if not getattr(coverage.get(a.objective), "is_met", False)),
            None,
        )
        all_done = total > 0 and next_ask is None
        bg = p["success_hover"] if all_done else p["brand_tint"]
        fg = "#ffffff" if all_done else p["text"]
        super().__init__(parent, bg=bg, cursor="hand2")

        row = tk.Frame(self, bg=bg)
        row.pack(fill=tk.X, padx=(10, 2), pady=4)
        if total:
            tk.Label(row, text=f"{met}/{total}", font=theme.font(9, "bold"), bg=bg, fg=fg).pack(
                side=tk.LEFT, padx=(0, 6))
        if next_ask is not None:
            text = t("openbook.hud.next", "Next: {objective}", objective=next_ask.objective)
        elif closing_level is not ClosingLevel.HIDDEN:
            text = t("openbook.hud.closing_open", "Closing script open")
        elif total:
            text = t("openbook.hud.closing_next", "All asked — time to close")
        else:
            text = t("openbook.chip", "\U0001f4d6 Open Book")
        label = tk.Label(row, text=text, font=theme.font(9), bg=bg, fg=fg, anchor="w")
        label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        close = tk.Label(row, text="✕", font=theme.font(9), bg=bg, fg=fg, cursor="hand2")
        close.pack(side=tk.RIGHT)
        close.bind("<Button-1>", lambda e: on_unpin())

        for widget in (self, row, label):
            widget.bind("<Button-1>", lambda e: on_open())


# ── OpenBookUsedBadge — post-session, honest record, not a penalty ─────────

def open_book_used_badge(parent: tk.Widget, aids: OpenBookAidsUsed) -> Optional[tk.Frame]:
    """Reusable in Feedback (UI-17) and History (UI-19) as well as here — the
    three aids are named separately because they are not degrees of one thing
    (§OpenBookUsedBadge)."""
    if not aids.any:
        return None
    p = theme.PALETTE
    parts = []
    if aids.briefed:
        parts.append(t("openbook.badge.briefed", "Briefed"))
    briefed_level = OpenBookLevel.CHECKLIST.step if aids.briefed else 0
    if aids.level > briefed_level:
        parts.append(t("openbook.badge", "Open Book Lv.{n}", n=aids.level))
    if aids.closing_level > 0:
        parts.append(t("openbook.badge.closing", "Closing script used"))
    if not parts:
        return None
    badge = tk.Frame(parent, bg=p["brand_tint"])
    tk.Label(badge, text="\U0001f4d6 " + " · ".join(parts), font=theme.font(8, "bold"),
              bg=p["brand_tint"], fg=p["accent_hover"]).pack(padx=8, pady=3)
    return badge


# ── OpenBookBriefingDialog — pre-visit "Go in Cold" / "Review First" gate ──

class OpenBookBriefingDialog:
    """Blocking two-step dialog shown before a live encounter starts, when
    :func:`app.analysis.open_book_engine.should_gate_briefing` says to gate.

    Deliberately not dismissable by clicking outside or Escape (§진입점 —
    Android's ``onDismissRequest = {}``): the learner must make the choice,
    because starting the microphone must wait until they do.
    """

    def __init__(self, parent: tk.Misc, card: OpenBookCard) -> None:
        self._parent = parent
        self._card = card

    def show(self) -> bool:
        """Returns ``True`` when the learner reviewed the case notes first
        ("Start conversation"), ``False`` for "Go in Cold"."""
        p = theme.PALETTE
        result = {"briefed": False}
        dlg = tk.Toplevel(self._parent)
        dlg.title(t("openbook.brief.title", "How would you like to begin?"))
        dlg.resizable(False, False)
        dlg.protocol("WM_DELETE_WINDOW", lambda: None)  # forced choice
        dlg.grab_set()

        body = tk.Frame(dlg, bg=p["surface"], padx=22, pady=18)
        body.pack(fill=tk.BOTH, expand=True)

        state = {"step": "choice", "showing_sample": False}

        def render() -> None:
            for child in body.winfo_children():
                child.destroy()
            if state["step"] == "choice":
                _render_choice()
            else:
                _render_preview()

        def _render_choice() -> None:
            tk.Label(body, text=t("openbook.brief.title", "How would you like to begin?"),
                      font=theme.font(12, "bold"), bg=p["surface"], fg=p["text"]).pack(anchor="w")
            tk.Label(body, text=t("openbook.brief.subtitle",
                     "Choose how much context you want before the conversation starts."),
                     font=theme.font(9), bg=p["surface"], fg=p["text_muted"], wraplength=380,
                     justify=tk.LEFT).pack(anchor="w", pady=(6, 14))

            cold = tk.Frame(body, bg=p["surface"])
            cold.pack(fill=tk.X, pady=(0, 10))
            tk.Label(cold, text=t("openbook.brief.cold_title", "Go in Cold"),
                      font=theme.font(10, "bold"), bg=p["surface"], fg=p["text"]).pack(anchor="w")
            tk.Label(cold, text=t("openbook.brief.cold_body", "Start the conversation with no case preview."),
                      font=theme.font(9), bg=p["surface"], fg=p["text_muted"]).pack(anchor="w")

            review = tk.Frame(body, bg=p["surface"])
            review.pack(fill=tk.X, pady=(0, 14))
            tk.Label(review, text=t("openbook.brief.review_title", "Review First"),
                      font=theme.font(10, "bold"), bg=p["surface"], fg=p["text"]).pack(anchor="w")
            tk.Label(review, text=t("openbook.brief.review_body", "Read the case notes before you begin."),
                      font=theme.font(9), bg=p["surface"], fg=p["text_muted"]).pack(anchor="w")

            row = tk.Frame(body, bg=p["surface"])
            row.pack(fill=tk.X)
            ttk.Button(row, text=t("openbook.brief.review_title", "Review First"),
                       command=_go_review).pack(side=tk.RIGHT)
            ttk.Button(row, text=t("openbook.brief.cold_title", "Go in Cold"),
                       command=_go_cold).pack(side=tk.RIGHT, padx=(0, 8))

        def _render_preview() -> None:
            showing_sample = state["showing_sample"]
            card = self._card
            title = (t("openbook.brief.sample_title", "Sample questions") if showing_sample
                     else t("openbook.brief.notes_title", "Case notes"))
            tk.Label(body, text=title, font=theme.font(12, "bold"), bg=p["surface"], fg=p["text"]).pack(
                anchor="w")

            scroll = tk.Frame(body, bg=p["surface"])
            scroll.pack(fill=tk.BOTH, expand=True, pady=(8, 10))

            if showing_sample:
                tk.Label(scroll, text=t("openbook.phrases_body",
                         "Use these as a starting point. Say them as written, or make them your own."),
                         font=theme.font(9), bg=p["surface"], fg=p["text_muted"], wraplength=380,
                         justify=tk.LEFT).pack(anchor="w", pady=(0, 6))
                sample = [a for a in card.must_ask if a.say]
                if not sample:
                    tk.Label(scroll, text=t("openbook.no_sample_questions",
                             "This case has no sample questions yet. Start when you're ready."),
                             font=theme.font(9), bg=p["surface"], fg=p["text_muted"],
                             wraplength=380, justify=tk.LEFT).pack(anchor="w")
                else:
                    for ask in sample:
                        row = tk.Frame(scroll, bg=p["surface_alt"])
                        row.pack(fill=tk.X, pady=2)
                        tk.Label(row, text=ask.objective, font=theme.font(9, "bold"),
                                  bg=p["surface_alt"], fg=p["text"], anchor="w", wraplength=360,
                                  justify=tk.LEFT).pack(fill=tk.X, padx=8, pady=(6, 0))
                        tk.Label(row, text=f"“{ask.say}”", font=theme.font(10),
                                  bg=p["surface_alt"], fg=p["primary"], anchor="w", wraplength=360,
                                  justify=tk.LEFT).pack(fill=tk.X, padx=8, pady=(0, 6))
            else:
                tk.Label(scroll, text=t("openbook.brief.notes_hint",
                         "Take a moment to read the note. Open sample questions if you want wording "
                         "before you start."),
                         font=theme.font(9), bg=p["surface"], fg=p["text_muted"], wraplength=380,
                         justify=tk.LEFT).pack(anchor="w", pady=(0, 6))
                diag = tk.Frame(scroll, bg=p["brand_tint"])
                diag.pack(fill=tk.X, pady=(0, 8))
                tk.Label(diag, text=card.diagnosis, font=theme.font(11, "bold"), bg=p["brand_tint"],
                          fg=p["text"], anchor="w", wraplength=340, justify=tk.LEFT).pack(
                    fill=tk.X, padx=10, pady=(8, 0 if card.one_liner else 8))
                if card.one_liner:
                    tk.Label(diag, text=card.one_liner, font=theme.font(9), bg=p["brand_tint"],
                              fg=p["text_muted"], anchor="w", wraplength=340, justify=tk.LEFT).pack(
                        fill=tk.X, padx=10, pady=(2, 8))
                if card.must_ask:
                    tk.Label(scroll, text=t("openbook.brief.ask", "This diagnosis asks you to check:"),
                              font=theme.font(9, "bold"), bg=p["surface"], fg=p["text"], anchor="w").pack(
                        anchor="w", pady=(0, 2))
                    for ask in card.must_ask:
                        tk.Label(scroll, text=f"• {ask.objective}", font=theme.font(9),
                                  bg=p["surface"], fg=p["text"], anchor="w", wraplength=360,
                                  justify=tk.LEFT).pack(anchor="w")

            tk.Label(body, text=t(
                "openbook.disclaimer",
                "Open Book gives you the clinical answer so you can focus on saying it in English. "
                "Using it is never penalized."),
                font=theme.font(7, "italic"), bg=p["surface"], fg=p["text_subtle"],
                wraplength=380, justify=tk.LEFT).pack(anchor="w", pady=(0, 10))

            row = tk.Frame(body, bg=p["surface"])
            row.pack(fill=tk.X)
            ttk.Button(row, text=t("openbook.brief.start", "Start conversation"),
                       command=_start).pack(side=tk.RIGHT)
            toggle_text = (t("openbook.brief.back_to_notes", "Back to case notes") if showing_sample
                           else t("openbook.brief.open_sample", "Open sample questions"))
            ttk.Button(row, text=toggle_text, command=_toggle_sample).pack(side=tk.RIGHT, padx=(0, 8))

        def _go_cold() -> None:
            result["briefed"] = False
            dlg.destroy()

        def _go_review() -> None:
            state["step"] = "preview"
            render()

        def _toggle_sample() -> None:
            state["showing_sample"] = not state["showing_sample"]
            render()

        def _start() -> None:
            result["briefed"] = True
            dlg.destroy()

        render()
        from app.ui import dialogs
        dialogs.place_window(dlg, self._parent)
        self._parent.winfo_toplevel().wait_window(dlg)
        return result["briefed"]


__all__ = [
    "MustAskRow",
    "OpenBookBriefingDialog",
    "OpenBookChip",
    "OpenBookHudStrip",
    "OpenBookPhrasesChip",
    "OpenBookSheet",
    "open_book_used_badge",
    "speak_phrase",
]
