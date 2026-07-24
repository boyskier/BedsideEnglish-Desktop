import json
import os
import tkinter as tk
from app.ui import theme
from tkinter import ttk
from typing import Optional

import config
from app.analysis.exam_mode import KIND_LABELS, build_exam_prompt, list_exam_scenarios
from app.i18n import t
from app.ui.session_base import SessionBase


def _load_eval(template_name: str) -> Optional[dict]:
    path = os.path.join(config.EVAL_DIR, f"{template_name}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return None


class ExamTab(SessionBase):
    def __init__(self, parent: ttk.Notebook, dev_mode: bool = False):
        self.frame = tk.Frame(parent, bg=theme.PALETTE["bg"])
        super().__init__(self.frame, dev_mode=dev_mode)
        self.mode = "exam"
        self._all_scenarios = list_exam_scenarios()
        self._build_ui()

    def _build_ui(self) -> None:
        selector = tk.Frame(self.frame, bg="#f9fafb", relief=tk.FLAT, bd=0, highlightbackground="#e5e7eb", highlightthickness=1)
        selector.pack(fill=tk.X, padx=6, pady=4)

        tk.Label(selector, text=t("exam.type_label", "Exam type:"), bg="#f9fafb", font=("Segoe UI", 10)).grid(
            row=0, column=0, padx=8, pady=6, sticky="w"
        )
        self._kind_var = tk.StringVar()
        self._kind_cb = ttk.Combobox(
            selector,
            textvariable=self._kind_var,
            values=[KIND_LABELS[k] for k in KIND_LABELS],
            width=22,
            state="readonly",
        )
        self._kind_cb.grid(row=0, column=1, padx=4, pady=6)
        self._kind_cb.bind("<<ComboboxSelected>>", self._on_kind_change)

        tk.Label(selector, text=t("exam.scenario_label", "Scenario:"), bg="#f9fafb", font=("Segoe UI", 10)).grid(
            row=0, column=2, padx=8, pady=6, sticky="w"
        )
        self._scenario_var = tk.StringVar()
        self._scenario_cb = ttk.Combobox(
            selector, textvariable=self._scenario_var, width=42, state="readonly"
        )
        selector.columnconfigure(3, weight=1)
        self._scenario_cb.grid(row=0, column=3, padx=4, pady=6, sticky="ew")
        self._scenario_cb.bind("<<ComboboxSelected>>", self._on_scenario_change)

        self._info_var = tk.StringVar(value="")
        tk.Label(
            selector,
            textvariable=self._info_var,
            bg="#f9fafb",
            font=("Segoe UI", 9),
            foreground="#4b5563",
            wraplength=760,
            justify=tk.LEFT,
        ).grid(row=1, column=0, columnspan=4, padx=8, pady=(0, 6), sticky="w")

        self._kind_cb.current(0)
        self._on_kind_change()

        session_container = tk.Frame(self.frame)
        session_container.pack(fill=tk.BOTH, expand=True)
        self._build_session_ui(session_container)
        self.refresh_phrase_helper()

    def _kind_key(self) -> str:
        label = self._kind_var.get()
        return {v: k for k, v in KIND_LABELS.items()}.get(label, "diagnostic")

    def _on_kind_change(self, event=None) -> None:
        kind = self._kind_key()
        scenarios = [s for s in self._all_scenarios if s.get("kind") == kind]
        self._scenario_items = scenarios
        self._scenario_cb["values"] = [f"{s.get('id')} - {s.get('title')}" for s in scenarios]
        if scenarios:
            self._scenario_cb.current(0)
            self._on_scenario_change()

    def _on_scenario_change(self, event=None) -> None:
        idx = self._scenario_cb.current()
        if idx < 0 or not hasattr(self, "_scenario_items"):
            return
        scenario = dict(self._scenario_items[idx])
        scenario["exam_mode"] = True
        self.current_case = scenario
        self.current_eval = _load_eval(scenario.get("eval_template", "diagnostic_clinical_english"))
        minutes = scenario.get("station_minutes", "?")
        self._info_var.set(
            f"{scenario.get('learning_objective', '')}  |  Station: {minutes} min  |  "
            "Score is AI-estimated practice feedback, not an official result."
        )
        self.refresh_phrase_helper()

    def select_scenario(self, kind: str | None = None, scenario_id: str | None = None) -> None:
        if kind:
            label = KIND_LABELS.get(kind)
            values = list(self._kind_cb["values"])
            if label in values:
                self._kind_cb.current(values.index(label))
                self._on_kind_change()
        if scenario_id and hasattr(self, "_scenario_items"):
            for idx, scenario in enumerate(self._scenario_items):
                if scenario.get("id") == scenario_id:
                    self._scenario_cb.current(idx)
                    self._on_scenario_change()
                    break

    def _build_system_prompt(self) -> str:
        return build_exam_prompt(self.current_case or {})
