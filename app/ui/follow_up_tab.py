"""Patient Follow-up tab (UI-09) — established-patient review practice.

An established-patient visit assumes the doctor has already read the chart,
so this tab shows that "chart" (clinician_brief) up front — first as a
pre-session briefing screen, then again as a non-modal mid-session reference
— rather than turning the mode into a memory test (Android's own comment on
`FollowUpBriefingScreen`). Android hosts both on the unified PracticeScreen
(UI-18); desktop's per-mode tabs give this its own tab instead, the same
choice UI-10's Team Communication tab made.
"""
from __future__ import annotations

import json
import os
import tkinter as tk
from tkinter import ttk

import config
from app.analysis.follow_up_flow import with_follow_up_practice_focus
from app.i18n import t
from app.ui import theme
from app.ui.follow_up_chart import (
    render_english_plan_card,
    render_follow_up_cards,
    show_follow_up_chart_sheet,
)
from app.ui.session_base import SessionBase
from app.ui.widgets import ScrollableFrame
from app.analysis.prompt_builder import build_follow_up_patient_prompt


def _case_label(case: dict) -> str:
    title = str(case.get("visit_title") or "").strip()
    reason = str(case.get("follow_up_reason") or "").strip()
    name = str(case.get("patient_name") or case.get("id") or "?").strip()
    if title:
        return f"{name} · {title}"
    if reason:
        return f"{name} · {reason}"
    return name


class FollowUpTab(SessionBase):
    def __init__(self, parent: ttk.Notebook, dev_mode: bool = False):
        self.frame = tk.Frame(parent, bg=theme.PALETTE["bg"])
        super().__init__(self.frame, dev_mode=dev_mode)
        self.mode = "follow_up"
        self._cases: list[dict] = self._load_cases()
        # _sample_questions_opened is sticky for this case attempt (§핵심
        # 판단, never resets back to False once True — decides practice_focus
        # at start time); _showing_sample_questions is just which content the
        # toggle button currently displays and freely flips both ways.
        self._sample_questions_opened = False
        self._showing_sample_questions = False
        self._build_ui()
        self._on_case_change()

    def _load_cases(self) -> list[dict]:
        case_dir = os.path.join(config.CASES_DIR, "follow_up")
        cases = []
        if not os.path.isdir(case_dir):
            return cases
        for fname in sorted(os.listdir(case_dir)):
            if not fname.endswith(".json"):
                continue
            try:
                with open(os.path.join(case_dir, fname), encoding="utf-8") as f:
                    cases.append(json.load(f))
            except Exception:
                continue
        cases.sort(key=_case_label)
        return cases

    def _load_eval(self) -> dict | None:
        path = os.path.join(config.EVAL_DIR, "follow_up.json")
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    # ── shell ─────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        p = theme.PALETTE
        ctrl = tk.Frame(self.frame, bg="#f3f4f6", relief=tk.FLAT, bd=0,
                        highlightbackground="#e5e7eb", highlightthickness=1)
        ctrl.pack(fill=tk.X, padx=6, pady=4)
        tk.Label(ctrl, text=t("follow_up.case_label", "Case:"), bg="#f3f4f6",
                 font=("Segoe UI", 10)).grid(row=0, column=0, padx=8, pady=6,
                                             sticky="w")
        labels = [_case_label(c) for c in self._cases]
        self._case_var = tk.StringVar()
        if labels:
            self._case_var.set(labels[0])
        self._case_cb = ttk.Combobox(ctrl, textvariable=self._case_var,
                                     values=labels, width=55, state="readonly")
        self._case_cb.grid(row=0, column=1, padx=4, pady=6, sticky="w")
        self._case_cb.bind("<<ComboboxSelected>>", self._on_case_change)
        ctrl.columnconfigure(1, weight=1)

        content = tk.Frame(self.frame, bg=p["bg"])
        content.pack(fill=tk.BOTH, expand=True)

        self._briefing_scroll = ScrollableFrame(content, bg=p["bg"])
        self._briefing_area = self._briefing_scroll.scrollable_frame

        self._session_area = tk.Frame(content)
        self._build_session_ui(self._session_area)

        self._briefing_scroll.pack(fill=tk.BOTH, expand=True)

    def _current_case(self) -> dict | None:
        idx = self._case_cb.current()
        if idx < 0 or idx >= len(self._cases):
            return None
        return self._cases[idx]

    def _on_case_change(self, event=None) -> None:
        case = self._current_case()
        self.current_case = dict(case) if case else None
        self.current_eval = self._load_eval()
        self._sample_questions_opened = False
        self._showing_sample_questions = False
        self._render_briefing()

    # ── briefing screen ───────────────────────────────────────────────────

    def _render_briefing(self) -> None:
        p = theme.PALETTE
        for child in self._briefing_area.winfo_children():
            child.destroy()
        if not self.current_case:
            return

        showing = self._showing_sample_questions
        title = (t("follow_up.sample_questions_title", "Sample questions")
                 if showing else t("follow_up.case_notes_title", "Case notes"))
        subtitle = (t("follow_up.sample_questions_subtitle",
                      "Phrasing ideas for today's chart-review questions.")
                   if showing else t("follow_up.case_notes_subtitle",
                                    "Review the chart before you start."))
        tk.Label(self._briefing_area, text=title, font=theme.font_title_large(),
                 bg=p["bg"], fg=p["text"], anchor="w").pack(fill=tk.X, padx=16,
                                                            pady=(16, 0))
        tk.Label(self._briefing_area, text=subtitle, font=theme.font(9),
                 bg=p["bg"], fg=p["text_muted"], anchor="w").pack(
            fill=tk.X, padx=16, pady=(0, 12))

        if showing:
            render_english_plan_card(self._briefing_area, self.current_case)
        else:
            render_follow_up_cards(self._briefing_area, self.current_case)

        toggle_text = (t("follow_up.back_to_case_notes", "Back to case notes")
                      if showing
                      else t("follow_up.open_sample_questions", "Open sample questions"))
        ttk.Button(self._briefing_area, text=toggle_text,
                  command=self._on_toggle_sample_questions).pack(
            fill=tk.X, padx=16, pady=(4, 12))

        warning = tk.Frame(self._briefing_area, bg=p["accent"])
        warning.pack(fill=tk.X, padx=16, pady=(0, 12))
        tk.Label(warning, text=t("follow_up.private_info_warning",
                                 "The patient's private history is deliberately "
                                 "hidden. Draw it out with focused, "
                                 "non-judgmental questions."),
                 font=theme.font(9), bg=p["accent"], fg=p["on_accent"],
                 wraplength=440, justify=tk.LEFT, anchor="w").pack(
            fill=tk.X, padx=12, pady=8)

        ttk.Button(self._briefing_area,
                  text=t("follow_up.start_btn",
                         "I have reviewed the chart — start follow-up"),
                  style=theme.SUCCESS_BUTTON,
                  command=self._on_reviewed_start).pack(fill=tk.X, padx=16,
                                                        pady=(0, 20), ipady=6)

    def _on_toggle_sample_questions(self) -> None:
        self._showing_sample_questions = not self._showing_sample_questions
        if self._showing_sample_questions:
            # Sticky once opened (§핵심 판단): toggling back to "Case notes"
            # flips the display but never un-sets this — only picking a
            # different case (see _on_case_change) resets it.
            self._sample_questions_opened = True
        self._render_briefing()

    def _on_reviewed_start(self) -> None:
        if not self.current_case:
            return
        self.current_case = with_follow_up_practice_focus(
            self.current_case, self._sample_questions_opened)
        self._briefing_scroll.pack_forget()
        self._session_area.pack(fill=tk.BOTH, expand=True)
        self._on_start()

    # ── mid-session chart sheet ──────────────────────────────────────────

    def _add_extra_controls(self, ctrl_frame: tk.Frame) -> None:
        ttk.Button(ctrl_frame, text=t("follow_up.chart_review_btn", "📋 Chart review"),
                  command=self._open_chart_sheet).pack(side=tk.RIGHT, padx=6,
                                                       pady=6)

    def _open_chart_sheet(self) -> None:
        if not self.current_case:
            return
        show_follow_up_chart_sheet(self.frame, self.current_case)

    def _build_system_prompt(self) -> str:
        return build_follow_up_patient_prompt(self.current_case or {})
