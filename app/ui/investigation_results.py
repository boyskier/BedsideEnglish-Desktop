"""Tkinter views for case-authored tests and results."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Sequence

from app.analysis.investigation_results import (
    ClinicalResult,
    InvestigationEvent,
    value_with_unit,
)
from app.i18n import t
from app.ui import dialogs, theme


def _results_table(parent: tk.Widget, results: Sequence[ClinicalResult]) -> ttk.Treeview:
    table = ttk.Treeview(
        parent,
        columns=("test", "result", "reference", "details"),
        show="headings",
        height=max(1, min(7, len(results))),
    )
    for column, label, width in (
        ("test", t("investigation.test", "Test"), 190),
        ("result", t("investigation.result", "Result"), 180),
        ("reference", t("investigation.reference", "Reference"), 110),
        ("details", t("investigation.details", "Details"), 240),
    ):
        table.heading(column, text=label)
        table.column(column, width=width, minwidth=80, anchor=tk.W)
    table.tag_configure("critical", foreground=theme.PALETTE["danger"])
    table.tag_configure("abnormal", foreground="#b45309")
    for result in results:
        details = " · ".join(
            value for value in (result.specimen, result.collected_at, result.note) if value
        )
        flag = result.flag.capitalize()
        rendered = value_with_unit(result) + (f" ({flag})" if flag else "")
        tag = "critical" if result.flag == "critical" else (
            "abnormal" if result.flag in {"high", "low", "abnormal", "positive"} else ""
        )
        table.insert("", tk.END, values=(
            result.test, rendered, result.reference_range or "—", details,
        ), tags=(tag,) if tag else ())
    table.pack(fill=tk.BOTH, expand=True, pady=(4, 8))
    return table


def show_pre_encounter_results(parent: tk.Widget, case_name: str,
                               results: Sequence[ClinicalResult]) -> bool:
    """Show authored pre-encounter results before opening the microphone."""
    accepted = [False]
    win = tk.Toplevel(parent)
    win.title(t("investigation.pre_title", "Results available before the encounter"))
    win.transient(parent.winfo_toplevel())
    win.grab_set()
    win.minsize(720, 360)
    dialogs.banner(
        win, 1.0,
        t("investigation.pre_title", "Results available before the encounter"),
        subtitle=case_name,
    )
    body = tk.Frame(win, bg=theme.PALETTE["surface"], padx=16, pady=12)
    body.pack(fill=tk.BOTH, expand=True)
    tk.Label(
        body,
        text=t(
            "investigation.pre_body",
            "Review only the case-relevant results already available to the clinician. "
            "You can reopen them during the conversation.",
        ),
        bg=theme.PALETTE["surface"], fg=theme.PALETTE["text_muted"],
        anchor="w", justify=tk.LEFT, wraplength=680,
    ).pack(fill=tk.X, pady=(0, 8))
    _results_table(body, results)

    def close(start: bool = False) -> None:
        accepted[0] = start
        win.destroy()

    row = tk.Frame(body, bg=theme.PALETTE["surface"])
    row.pack(fill=tk.X)
    ttk.Button(row, text=t("common.cancel", "Cancel"), command=close).pack(side=tk.LEFT)
    ttk.Button(
        row,
        text=t("investigation.start", "Start encounter"),
        style=theme.PRIMARY_BUTTON,
        command=lambda: close(True),
    ).pack(side=tk.RIGHT)
    win.protocol("WM_DELETE_WINDOW", close)
    win.bind("<Escape>", lambda _event: close())
    dialogs.place_window(win, parent, 780, 480)
    parent.winfo_toplevel().wait_window(win)
    return accepted[0]


class InvestigationResultsWindow:
    """Live, refreshable Tests & results sheet."""

    def __init__(
        self,
        parent: tk.Widget,
        state_provider: Callable[[], tuple[
            Sequence[ClinicalResult], Sequence[InvestigationEvent],
            Sequence[InvestigationEvent], Sequence[InvestigationEvent],
        ]],
        on_order: Callable[[str], None],
        on_view: Callable[[str], None],
    ) -> None:
        self._state_provider = state_provider
        self._on_order = on_order
        self._on_view = on_view
        self.win = tk.Toplevel(parent)
        self.win.title(t("investigation.sheet_title", "Tests & results"))
        self.win.transient(parent.winfo_toplevel())
        self.win.minsize(760, 420)
        dialogs.banner(
            self.win, 1.0, t("investigation.sheet_title", "Tests & results"),
            subtitle=t(
                "investigation.sheet_subtitle",
                "Only results authored in this patient case can appear here.",
            ),
        )
        outer = tk.Frame(self.win, bg=theme.PALETTE["surface"])
        outer.pack(fill=tk.BOTH, expand=True)
        canvas = tk.Canvas(outer, bg=theme.PALETTE["surface"], highlightthickness=0)
        scrollbar = ttk.Scrollbar(outer, orient=tk.VERTICAL, command=canvas.yview)
        self.body = tk.Frame(canvas, bg=theme.PALETTE["surface"], padx=16, pady=12)
        window_id = canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window_id, width=e.width))
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.render()
        dialogs.place_window(self.win, parent, 860, 620)

    def _heading(self, text: str) -> None:
        tk.Label(
            self.body, text=text, bg=theme.PALETTE["surface"],
            fg=theme.PALETTE["text"], font=("Segoe UI", 10, "bold"), anchor="w",
        ).pack(fill=tk.X, pady=(10, 2))

    def _event_row(self, event: InvestigationEvent, action: str,
                   callback: Callable[[str], None]) -> None:
        row = tk.Frame(
            self.body, bg=theme.PALETTE["surface_alt"],
            highlightbackground=theme.PALETTE["border"], highlightthickness=1,
        )
        row.pack(fill=tk.X, pady=3)
        tk.Label(
            row, text=event.title, bg=theme.PALETTE["surface_alt"],
            fg=theme.PALETTE["text"], font=("Segoe UI", 9, "bold"), anchor="w",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=10, pady=8)

        def run() -> None:
            callback(event.id)
            self.render()

        ttk.Button(row, text=action, command=run).pack(side=tk.RIGHT, padx=8, pady=5)

    def render(self) -> None:
        for child in self.body.winfo_children():
            child.destroy()
        available, authored, pending, revealed = self._state_provider()
        active_ids = {event.id for event in (*pending, *revealed)}
        orderable = [event for event in authored if event.id not in active_ids]
        if available:
            self._heading(t("investigation.available_before", "Available before encounter"))
            _results_table(self.body, available)
        if orderable:
            self._heading(t("investigation.order_during", "Order during encounter"))
            for event in orderable:
                self._event_row(event, t("investigation.order", "Order"), self._on_order)
        if pending:
            self._heading(t("investigation.results_available", "Results available"))
            for event in pending:
                self._event_row(event, t("investigation.view", "View result"), self._on_view)
        if revealed:
            self._heading(t("investigation.reviewed", "Reviewed results"))
            for event in revealed:
                self._heading(event.title)
                _results_table(self.body, event.results)
        if not any((available, authored, pending, revealed)):
            tk.Label(
                self.body,
                text=t("investigation.none", "No authored tests or results for this case."),
                bg=theme.PALETTE["surface"], fg=theme.PALETTE["text_muted"],
            ).pack(anchor="w", pady=16)


def show_investigation_results(parent: tk.Widget, state_provider, on_order, on_view):
    return InvestigationResultsWindow(parent, state_provider, on_order, on_view)


__all__ = [
    "show_pre_encounter_results", "show_investigation_results", "InvestigationResultsWindow",
]
