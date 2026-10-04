"""UI-01's pronunciation card path — perception before production.

Port of the pronunciation half of Android `SrsScreen.kt`'s "speaking stage",
built on the already-ported `pronunciation_drill_builder.build()` (LOG-33):
a perception check on the contrast (when the pattern has a clean minimal
pair) followed by the staged production drill, auto-advancing on each pass.
Only the final stage's result reaches `update_error_item_review` — the
earlier stages are encoding practice, not the graded review.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from app.analysis import pronunciation_drill_builder as drill_builder
from app.analysis import redo_session, redo_transfer
from app.db import queries

_PANEL_BG = "#eef2ff"


class PronunciationDrillPanel(tk.Frame):
    def __init__(
        self,
        parent: tk.Misc,
        item: dict,
        domain: str = "clinical",
        on_result: Optional[Callable[[bool], None]] = None,
    ) -> None:
        super().__init__(parent, bg=_PANEL_BG, highlightbackground="#c7d2fe",
                          highlightthickness=1)
        self._item = item
        self._domain = domain
        self._on_result = on_result
        self._stages = drill_builder.build(
            str(item.get("corrected") or ""), str(item.get("category") or ""), domain)
        self._stage_index = 0
        self._perception_done = not (self._stages and self._stages[0].minimal_pair)
        self._answered = False
        self._render()

    def _render(self) -> None:
        for child in self.winfo_children():
            child.destroy()
        if not self._stages:
            return
        if not self._perception_done:
            self._render_perception_stage()
        else:
            self._render_production_stage()

    # ── perception: "can you hear the contrast?" ────────────────────────────

    def _render_perception_stage(self) -> None:
        from app.i18n import t
        stage = self._stages[0]
        left, right = stage.minimal_pair
        tk.Label(self, text=t("srs.perception_title", "👂 Hear the contrast"),
                 bg=_PANEL_BG, fg="#3730a3", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", padx=10, pady=(8, 2))
        tk.Label(self, text=stage.instruction, bg=_PANEL_BG, fg="#4b5563",
                  font=("Segoe UI", 8), wraplength=560, justify=tk.LEFT).pack(
            anchor="w", padx=10, pady=(0, 6))
        row = tk.Frame(self, bg=_PANEL_BG)
        row.pack(fill=tk.X, padx=10, pady=(0, 8))
        for word in (left, right):
            ttk.Button(row, text=f"▶ {word}",
                       command=lambda w=word: self._speak(w)).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(self, text=t("srs.perception_continue", "I can hear the difference — continue"),
                   command=self._finish_perception).pack(anchor="w", padx=10, pady=(0, 8))

    def _speak(self, text: str) -> None:
        from app.ui.redo_panel import speak
        speak(text)

    def _finish_perception(self) -> None:
        self._perception_done = True
        self._render()

    # ── production: walk the remaining stages ───────────────────────────────

    def _current_production_stage(self):
        stages = self._stages[1:] if self._stages[0].minimal_pair else self._stages
        if self._stage_index >= len(stages):
            return None
        return stages[self._stage_index], self._stage_index == len(stages) - 1

    def _render_production_stage(self) -> None:
        from app.i18n import t
        from app.ui.speaking_attempt_panel import SpeakingAttemptPanel
        from app.ui.redo_panel import redo_judge, speak

        current = self._current_production_stage()
        if current is None:
            return
        stage, is_last = current
        tk.Label(self, text=f"🗣 {stage.label}", bg=_PANEL_BG, fg="#3730a3",
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=10, pady=(8, 2))
        if stage.instruction:
            tk.Label(self, text=stage.instruction, bg=_PANEL_BG, fg="#4b5563",
                      font=("Segoe UI", 8), wraplength=560, justify=tk.LEFT).pack(
                anchor="w", padx=10, pady=(0, 4))
        tk.Label(self, text=stage.text, bg=_PANEL_BG, fg="#1f2937", font=("Segoe UI", 11, "bold"),
                  wraplength=560, justify=tk.LEFT).pack(anchor="w", padx=10, pady=(0, 6))

        target = redo_transfer.RedoTarget(
            original=str(self._item.get("original") or ""), corrected=stage.text,
            explanation=str(self._item.get("explanation") or ""))
        judge = redo_judge(target)
        verdict_box: dict = {}
        apply_row = tk.Frame(self, bg=_PANEL_BG)

        attempt = SpeakingAttemptPanel(
            self, target_text=stage.text, judge=judge,
            on_verdict=lambda v: (verdict_box.__setitem__("v", v),
                                   apply_row.pack(fill=tk.X, padx=10, pady=(0, 8))),
            on_speak_target=lambda: speak(stage.text), bg=_PANEL_BG,
        )
        attempt.pack(fill=tk.X, padx=10, pady=(0, 4))

        if judge is None:
            apply_row.pack(fill=tk.X, padx=10, pady=(0, 8))
            ttk.Button(apply_row, text=t("srs.still_learning", "STILL LEARNING"),
                       command=lambda: self._advance(False, is_last)).pack(side=tk.LEFT)
            ttk.Button(apply_row, text=t("srs.got_it", "GOT IT"),
                       command=lambda: self._advance(True, is_last)).pack(side=tk.LEFT, padx=6)
        else:
            ttk.Button(
                apply_row, text=t("srs.apply_result", "Apply this result"),
                command=lambda: self._advance(
                    bool(verdict_box.get("v") and verdict_box["v"].pass_), is_last),
            ).pack(side=tk.LEFT)

    def _advance(self, passed: bool, is_last: bool) -> None:
        if self._answered:
            return
        category = str(self._item.get("category") or "")
        redo_session.record_pronunciation_attempt(
            category, str(self._item.get("corrected") or ""), passed)
        if is_last:
            self._answered = True
            key = self._item.get("key")
            if key:
                try:
                    queries.update_error_item_review(key, passed)
                except Exception:
                    pass
            if self._on_result is not None:
                self._on_result(passed)
            return
        if passed:
            self._stage_index += 1
        self._render()
