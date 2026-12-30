"""Shared rendering for the two practice-experience choice cards (UI-15).

Used by the forced full-screen onboarding step, the non-forced post-onboarding
prompt dialog, and (eventually) the Preferences radio — one widget so the copy
and layout can't drift between the three entry points, mirroring Android's
``ExperienceChoiceCard`` being reused by ``PracticeExperienceScreen`` and
``PracticeExperiencePromptDialog``.
"""
from __future__ import annotations

import tkinter as tk
from typing import Callable

from app.i18n import t
from app.practice_experience import ALL_FEATURES, EVERYDAY_ENGLISH, KOREAN_CPX, set_experience
from app.ui import dialogs, theme


def _bind_recursive(widget: tk.Widget, handler: Callable[[], None]) -> None:
    widget.bind("<Button-1>", lambda _e: handler())
    for child in widget.winfo_children():
        _bind_recursive(child, handler)


def build_experience_cards(parent: tk.Widget, on_select: Callable[[str], None],
                            scale: float = 1.0, compact: bool = False) -> tk.Frame:
    """Render the three practice-experience cards.

    "Patient & everyday English", "Everyday English only", and the Korean CPX
    track. ``on_select`` is called with :data:`ALL_FEATURES`,
    :data:`EVERYDAY_ENGLISH` or :data:`KOREAN_CPX` when a card is clicked
    anywhere (the whole card is the hit target, matching Android's clickable
    ``Card``).
    """
    p = theme.PALETTE
    s = scale
    wrap = tk.Frame(parent, bg=p["bg"])
    wrap.pack(fill=tk.X)

    def _card(value: str, title: str, badge: str | None, desc: str, sub: str,
              emphasized: bool) -> None:
        pad = int((10 if compact else 14) * s)
        bg = p["brand_tint"] if emphasized else p["surface"]
        border = p["primary"] if emphasized else p["border"]
        card = tk.Frame(wrap, bg=bg, highlightthickness=2 if emphasized else 1,
                         highlightbackground=border, cursor="hand2")
        card.pack(fill=tk.X, pady=int(6 * s))

        head = tk.Frame(card, bg=bg)
        head.pack(fill=tk.X, padx=pad, pady=(pad, int(2 * s)))
        tk.Label(head, text=title, font=theme.font(11, "bold"), bg=bg,
                 fg=p["text"]).pack(side=tk.LEFT)
        if badge:
            tk.Label(head, text=badge, font=theme.font(7, "bold"), bg=p["primary"],
                      fg=p["on_primary"], padx=6, pady=1).pack(
                          side=tk.LEFT, padx=(int(8 * s), 0))
        tk.Label(head, text="›", font=theme.font(13), bg=bg,
                 fg=p["text_muted"]).pack(side=tk.RIGHT)

        tk.Label(card, text=desc, font=theme.font(9), bg=bg, fg=p["text"],
                 anchor="w", justify=tk.LEFT, wraplength=int(440 * s)).pack(
                     fill=tk.X, padx=pad, pady=(0, int(2 * s)))
        tk.Label(card, text=sub, font=theme.font(8), bg=bg, fg=p["text_muted"],
                 anchor="w", justify=tk.LEFT, wraplength=int(440 * s)).pack(
                     fill=tk.X, padx=pad, pady=(0, pad))

        _bind_recursive(card, lambda v=value: on_select(v))

    _card(
        ALL_FEATURES,
        t("practice_experience.all_title", "Patient & everyday English"),
        t("practice_experience.all_badge", "ALL FEATURES"),
        t("practice_experience.all_desc",
          "Every practice mode: patient encounters, interviews, teach-back, "
          "and everyday English."),
        t("practice_experience.all_sub",
          "Recommended for medical students, IMGs, and clinicians."),
        True,
    )
    _card(
        EVERYDAY_ENGLISH,
        t("practice_experience.everyday_title", "Everyday English only"),
        None,
        t("practice_experience.everyday_desc",
          "Patient-communication tools are hidden."),
        t("practice_experience.everyday_sub",
          "Your history and spaced-repetition reviews always stay visible."),
        False,
    )
    # Written in Korean on purpose, whatever the UI language: this track exists
    # only for Korean medical students (Android `PracticeExperienceScreen`).
    _card(
        KOREAN_CPX,
        "한국 의사국시 CPX (한국어)",
        None,
        "한국어 표준화 환자와 CPX 스테이션을 연습합니다. 병력청취, 신체진찰, 환자교육, "
        "환자-의사 관계와 진단·계획을 채점합니다."
        if not compact else "한국어 표준화 환자와 CPX 스테이션 연습, 의학 내용 채점.",
        "국시 실기를 준비하는 한국 의대생용입니다. 영어 연습 기능은 숨겨집니다."
        if not compact else "국시 실기를 준비하는 한국 의대생용입니다.",
        False,
    )
    return wrap


class PracticeExperiencePromptDialog:
    """Non-forced post-onboarding nudge (entry ② of UI-15).

    For learners who completed onboarding before this feature existed (or via
    the legacy-user bypass): the app already runs in ``ALL_FEATURES`` while
    this is open, so dismissing via "Not now" or the window's close button
    changes nothing. ``on_close`` fires exactly once either way, so the caller
    can mark the prompt dismissed for the rest of this run.
    """

    def __init__(self, parent: tk.Widget, on_close=None):
        self._on_close = on_close
        self._closed = False

        self.win = tk.Toplevel(parent)
        self.win.title(t("practice_experience.prompt_title",
                         "Personalize your practice"))
        p = theme.PALETTE
        self.win.configure(bg=p["bg"])
        scale = dialogs.dpi_scale(self.win)
        self.win.resizable(False, False)
        dialogs.place_window(self.win, parent, 440, 480, scale=scale)
        self.win.protocol("WM_DELETE_WINDOW", self._not_now)

        tk.Label(self.win, text=t("practice_experience.prompt_title",
                                  "Personalize your practice"),
                 font=theme.font(13, "bold"), bg=p["bg"], fg=p["text"]).pack(
                     anchor="w", padx=int(20 * scale), pady=(int(18 * scale), 0))
        tk.Label(self.win, text=t("practice_experience.prompt_subtitle",
                                  "Choose what appears in the app."),
                 font=theme.font(9), bg=p["bg"], fg=p["text_muted"]).pack(
                     anchor="w", padx=int(20 * scale), pady=(int(2 * scale), int(12 * scale)))

        body = tk.Frame(self.win, bg=p["bg"])
        body.pack(fill=tk.BOTH, expand=True, padx=int(20 * scale))
        build_experience_cards(body, self._select, scale=scale, compact=True)

        footer = tk.Frame(self.win, bg=p["bg"])
        footer.pack(fill=tk.X, padx=int(20 * scale), pady=int(14 * scale))
        tk.Button(footer, text=t("practice_experience.not_now", "Not now"),
                  font=theme.font(9), bg=p["bg"], fg=p["text_muted"],
                  activebackground=p["bg"], activeforeground=p["text"],
                  relief=tk.FLAT, cursor="hand2", borderwidth=0,
                  command=self._not_now).pack(side=tk.RIGHT)

    def _select(self, value: str) -> None:
        set_experience(value)
        self._close()

    def _not_now(self) -> None:
        self._close()

    def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.win.destroy()
        except Exception:
            pass
        if self._on_close:
            self._on_close()
