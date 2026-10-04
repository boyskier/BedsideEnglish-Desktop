"""Team Communication tab (UI-10) — handoff/consult/read-back practice.

Android reaches ``TeamCommunicationBriefSheet`` from its case browser (UI-28,
not yet ported); the equivalent desktop entry point is this tab's case picker,
following the same pattern as ``teachback_tab``/``lounge_tab``. The brief
itself lives in ``app.ui.team_communication_brief`` since it is also reopened
mid-session as a reference (session_base's extra-controls hook below).
"""
import json
import os
import tkinter as tk
from tkinter import ttk

import config
from app.i18n import t
from app.ui import theme
from app.ui.session_base import SessionBase
from app.ui.team_communication_brief import show_team_communication_brief
from app.analysis.prompt_builder import build_patient_prompt


def _case_label(case: dict) -> str:
    brief = case.get("team_brief") or {}
    return (str(brief.get("title") or "").strip()
            or str(case.get("patient_name") or "").strip()
            or case.get("id", "?"))


class TeamCommunicationTab(SessionBase):
    def __init__(self, parent: ttk.Notebook, dev_mode: bool = False):
        self.frame = tk.Frame(parent, bg=theme.PALETTE["bg"])
        super().__init__(self.frame, dev_mode=dev_mode)
        self.mode = "team_communication"
        self._cases: list[dict] = self._load_cases()
        self._build_ui()
        self._on_case_change()

    def _load_cases(self) -> list[dict]:
        case_dir = os.path.join(config.CASES_DIR, "team_communication")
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

    def _load_eval(self, template_name: str) -> dict | None:
        path = os.path.join(config.EVAL_DIR, f"{template_name}.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        return None

    def _build_ui(self) -> None:
        ctrl = tk.Frame(self.frame, bg="#f3f4f6", relief=tk.FLAT, bd=0,
                        highlightbackground="#e5e7eb", highlightthickness=1)
        ctrl.pack(fill=tk.X, padx=6, pady=4)

        tk.Label(ctrl, text=t("team_comm.case_label", "Case:"), bg="#f3f4f6",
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

        tk.Label(ctrl, text=t("team_comm.hint",
                              "Handoffs are scored on structured communication, "
                              "not memory — the full brief is shown to you too, "
                              "same as your simulated colleague sees it."),
                 bg="#f3f4f6", font=("Segoe UI", 8), foreground="#6b7280",
                 wraplength=640, justify=tk.LEFT).grid(
            row=1, column=0, columnspan=2, padx=8, pady=(0, 6), sticky="w")

        if not self._cases:
            tk.Label(ctrl, text=t("team_comm.no_cases",
                                  "No team communication cases found."),
                     bg="#f3f4f6", font=("Segoe UI", 9), foreground="#b91c1c"
                     ).grid(row=2, column=0, columnspan=2, padx=8, pady=(0, 6),
                            sticky="w")

        session_container = tk.Frame(self.frame)
        session_container.pack(fill=tk.BOTH, expand=True)
        self._build_session_ui(session_container)

    def _current_case(self) -> dict | None:
        idx = self._case_cb.current()
        if idx < 0 or idx >= len(self._cases):
            return None
        return self._cases[idx]

    def select_case_by_id(self, case_id: str) -> bool:
        """Jump straight to a case by its JSON ``id`` (UI-16's Ward
        Communication dashboard shortcuts route here — SBAR/Consult/Read-back
        each pin one case rather than going through the combobox)."""
        for idx, case in enumerate(self._cases):
            if case.get("id") == case_id:
                self._case_cb.current(idx)
                self._case_var.set(_case_label(case))
                self._on_case_change()
                return True
        return False

    def _on_case_change(self, event=None) -> None:
        case = self._current_case()
        if not case:
            self.current_case = None
            self.current_eval = None
            return
        self.current_case = dict(case)
        self.current_eval = self._load_eval(case.get("eval_template", "sbar_handover"))

    # ── Session hooks ─────────────────────────────────────────────────────────

    def _add_extra_controls(self, ctrl_frame: tk.Frame) -> None:
        self._team_brief_btn = ttk.Button(
            ctrl_frame, text=t("team_comm.reopen_brief_btn", "👥 Team Brief"),
            command=self._reopen_brief,
        )
        self._team_brief_btn.pack(side=tk.RIGHT, padx=6, pady=6)

    def _reopen_brief(self) -> None:
        if not self.current_case:
            return
        show_team_communication_brief(self.frame, self.current_case,
                                      on_start=None, modal=False)

    def _on_start(self) -> None:
        if not self.current_case:
            super()._on_start()
            return

        def _confirmed_start() -> None:
            SessionBase._on_start(self)

        show_team_communication_brief(self.frame, self.current_case,
                                      on_start=_confirmed_start)

    def _build_system_prompt(self) -> str:
        return build_patient_prompt(self.current_case or {})
