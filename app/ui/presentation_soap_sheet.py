"""UI-11 · Presentation SOAP reference sheet (docs/parity/specs/UI-11.md).

A read-only reference over a live Attending Case Presentation session, so the
learner can glance at a section while continuing to speak — opening it never
touches the microphone. Always non-modal (unlike UI-10's pre-session brief):
this is only ever opened mid-session, and a modal here would do exactly what
the design note warns against — force a "read vs. speak" choice.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from app.i18n import t
from app.ui import dialogs, theme
from app.ui.widgets import ScrollableFrame
from app.analysis.presentation_builder import AI_SOAP_FIELD, STUDENT_SOAP_FIELD
from app.analysis.soap_note_formatter import presentation_soap_sections


def has_presentation_soap(case: dict | None) -> bool:
    """Whether the "SOAP" control-row button should render at all (§진입점) —
    the button itself must not exist when there is nothing to show."""
    if not isinstance(case, dict):
        return False
    return bool(str(case.get(AI_SOAP_FIELD) or "").strip()
                or str(case.get(STUDENT_SOAP_FIELD) or "").strip())


def _sources(case: dict) -> dict[str, tuple[str, list]]:
    """{key: (chip_label, sections)}, AI first — default selection is index 0."""
    sources: dict[str, tuple[str, list]] = {}
    ai_note = case.get(AI_SOAP_FIELD)
    if ai_note and str(ai_note).strip():
        sources["ai"] = (t("presentation_soap.ai_chip", "AI SOAP"),
                         presentation_soap_sections(ai_note))
    student_note = case.get(STUDENT_SOAP_FIELD)
    if student_note and str(student_note).strip():
        sources["student"] = (t("presentation_soap.student_chip", "My SOAP"),
                              presentation_soap_sections(student_note))
    return sources


def show_presentation_soap_sheet(parent: tk.Misc, case: dict) -> tk.Toplevel | None:
    """Open the sheet, or return None (no window created) if there is nothing
    to show — callers gate the entry button with :func:`has_presentation_soap`
    first, but this stays safe to call directly too."""
    sources = _sources(case or {})
    if not sources:
        return None

    win = tk.Toplevel(parent)
    win.title(t("presentation_soap.window_title", "SOAP reference"))
    p = theme.PALETTE
    win.configure(bg=p["surface"])
    scale = dialogs.dpi_scale(win)

    bar = dialogs.banner(win, scale, t("presentation_soap.title", "SOAP reference"),
                         subtitle=t("presentation_soap.subtitle",
                                    "Use it as a prompt, not a script. Your "
                                    "microphone stays live."))
    tk.Button(bar, text="✕", font=theme.font(11), relief=tk.FLAT,
             bg=p["primary"], fg=p["on_primary"], activebackground=p["primary_dark"],
             activeforeground=p["on_primary"], bd=0, cursor="hand2",
             command=win.destroy).place(
        relx=1.0, rely=0.0, anchor="ne", x=-int(10 * scale), y=int(10 * scale))

    body_wrap = ScrollableFrame(win, bg=p["surface"])
    body_wrap.pack(fill=tk.BOTH, expand=True)
    body = body_wrap.scrollable_frame

    active_key = tk.StringVar(value=next(iter(sources)))
    sections_area = tk.Frame(body, bg=p["surface"])

    def _render_sections() -> None:
        for child in sections_area.winfo_children():
            child.destroy()
        _label, sections = sources[active_key.get()]
        for section_label, section_text in sections:
            card = tk.Frame(sections_area, bg=p["surface_alt"])
            card.pack(fill=tk.X, padx=16, pady=6)
            inner = tk.Frame(card, bg=p["surface_alt"])
            inner.pack(fill=tk.X, padx=int(14 * scale), pady=int(12 * scale))
            if section_label:
                tk.Label(inner, text=section_label, font=theme.font(10, "bold"),
                         bg=p["surface_alt"], fg=p["primary"], anchor="w").pack(
                    fill=tk.X)
            tk.Label(inner, text=section_text, font=theme.font(10),
                     bg=p["surface_alt"], fg=p["text"], wraplength=400,
                     justify=tk.LEFT, anchor="w").pack(
                fill=tk.X, pady=(4, 0) if section_label else 0)

    if len(sources) > 1:
        # Tab chips only when there are two sources to choose between — a
        # single source is shown directly with no chip row (§표시 정보 2).
        chip_row = tk.Frame(body, bg=p["surface"])
        chip_row.pack(fill=tk.X, padx=16, pady=(16, 4))
        for key, (chip_label, _sections) in sources.items():
            ttk.Radiobutton(chip_row, text=chip_label, value=key,
                           variable=active_key, command=_render_sections
                           ).pack(side=tk.LEFT, padx=(0, 12))
        sections_area.pack(fill=tk.BOTH, expand=True, pady=(8, 16))
    else:
        sections_area.pack(fill=tk.BOTH, expand=True, pady=(16, 16))

    _render_sections()

    dialogs.retint_default_bg(win, p["surface"])
    dialogs.place_window(win, parent, width=480, height=560, scale=scale,
                         min_size=(360, 320))
    return win
