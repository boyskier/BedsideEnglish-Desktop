"""UI-10 · Team Communication brief sheet (docs/parity/specs/UI-10.md).

A handoff/consult assesses structured communication, not memory or guesswork,
so the facts the simulated colleague uses are shown to the learner too — before
the session (with Start/Back) and again during it as a reference (no action
buttons, and deliberately non-modal: a modal sheet would block the very
conversation the learner opened it to check).
"""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

from app.i18n import t
from app.ui import dialogs, theme
from app.ui.widgets import ScrollableFrame

# The 8 section labels are literal SBAR-structure names, not UI copy — Android
# does not run them through its translator (ui/I18n.kt) and desktop matches
# that rather than translating something that isn't prose.
_LIST_SECTIONS = (
    ("Background", "background"),
    ("Current status", "current_status"),
    ("Key data", "key_data"),
    ("Already done / pending", "treatments"),
)


def _extract_brief(case: dict | None) -> dict | None:
    if not isinstance(case, dict):
        return None
    brief = case.get("team_brief")
    return brief if isinstance(brief, dict) else None


def _str_list(brief: dict, key: str) -> list[str]:
    values = brief.get(key)
    if not isinstance(values, list):
        return []
    return [str(v).strip() for v in values if str(v).strip()]


def _render_header_card(parent: tk.Widget, brief: dict, task: str, urgency: str,
                        p: dict, scale: float) -> None:
    card = tk.Frame(parent, bg=p["surface"], highlightbackground=p["border"],
                    highlightthickness=1)
    card.pack(fill=tk.X, padx=16, pady=(16, 8))
    inner = tk.Frame(card, bg=p["surface"])
    inner.pack(fill=tk.X, padx=int(14 * scale), pady=int(12 * scale))

    title = str(brief.get("title", "")).strip()
    if title:
        tk.Label(inner, text=title, font=theme.font_title_large(), bg=p["surface"],
                 fg=p["text"], wraplength=440, justify=tk.LEFT, anchor="w").pack(
            fill=tk.X)

    task_line = " · ".join(part for part in (task, urgency.upper()) if part)
    if task_line:
        tk.Label(inner, text=task_line, font=theme.font_label_large(),
                 bg=p["surface"], fg=p["primary"], anchor="w").pack(
            fill=tk.X, pady=(4, 0))

    patient = str(brief.get("patient", "")).strip()
    if patient:
        tk.Label(inner, text=patient, font=theme.font(10, "bold"), bg=p["surface"],
                 fg=p["text"], wraplength=440, justify=tk.LEFT, anchor="w").pack(
            fill=tk.X, pady=(4, 0))

    location = str(brief.get("location", "")).strip()
    if location:
        tk.Label(inner, text=location, font=theme.font(9), bg=p["surface"],
                 fg=p["text_muted"], wraplength=440, justify=tk.LEFT,
                 anchor="w").pack(fill=tk.X, pady=(2, 0))


def _render_section(parent: tk.Widget, title: str, items: list[str], p: dict,
                    scale: float) -> None:
    if not items:
        return
    card = tk.Frame(parent, bg=p["surface"], highlightbackground=p["border"],
                    highlightthickness=1)
    card.pack(fill=tk.X, padx=16, pady=6)
    inner = tk.Frame(card, bg=p["surface"])
    inner.pack(fill=tk.X, padx=int(14 * scale), pady=int(12 * scale))

    tk.Label(inner, text=title, font=theme.font(10, "bold"), bg=p["surface"],
             fg=p["text"], anchor="w").pack(fill=tk.X)
    for value in items:
        row = tk.Frame(inner, bg=p["surface"])
        row.pack(fill=tk.X, pady=(6, 0))
        tk.Label(row, text="•", font=theme.font(10), bg=p["surface"],
                 fg=p["primary"]).pack(side=tk.LEFT, anchor="n", padx=(0, 8))
        tk.Label(row, text=value, font=theme.font(10), bg=p["surface"],
                 fg=p["text"], wraplength=400, justify=tk.LEFT, anchor="w").pack(
            side=tk.LEFT, fill=tk.X, expand=True)


def show_team_communication_brief(
    parent: tk.Misc,
    case: dict | None,
    *,
    on_start: Optional[Callable[[], None]] = None,
    modal: bool = True,
) -> tk.Toplevel:
    """Open the brief sheet.

    ``on_start`` present = the pre-session flow (Start/Back visible, Start
    disabled without a usable brief). ``on_start=None`` = the in-session
    reference reopen (no action buttons); pass ``modal=False`` for that case
    so the learner can keep talking while it's open.
    """
    win = tk.Toplevel(parent)
    win.title(t("team_brief.window_title", "Team Communication Brief"))
    p = theme.PALETTE
    win.configure(bg=p["surface"])
    scale = dialogs.dpi_scale(win)

    brief = _extract_brief(case)
    case_root = case if isinstance(case, dict) else {}
    case_type = (brief or {}).get("case_type", "")
    header_title = (t("team_brief.title_skill_drill", "Communication skill drill")
                    if case_type == "skill_drill"
                    else t("team_brief.title_default", "Team handoff brief"))
    dialogs.banner(win, scale, header_title,
                   subtitle=t("team_brief.subtitle",
                              "Keep this brief open during the conversation."))

    body_wrap = ScrollableFrame(win, bg=p["surface"])
    body_wrap.pack(fill=tk.BOTH, expand=True)
    body = body_wrap.scrollable_frame

    if brief is None:
        tk.Label(body, text=t("team_brief.no_data",
                              "This scenario has no learner briefing. Please "
                              "report this case."),
                 font=theme.font(10), bg=p["surface"], fg=p["text"],
                 wraplength=440, justify=tk.LEFT).pack(anchor="w", padx=16,
                                                       pady=16)
    else:
        task = str(brief.get("task") or case_root.get("communication_task", "")).strip()
        urgency = str(brief.get("urgency") or case_root.get("urgency", "")).strip()
        _render_header_card(body, brief, task, urgency, p, scale)

        situation = str(brief.get("situation", "")).strip()
        _render_section(body, "Situation", [situation] if situation else [], p, scale)
        for title, key in _LIST_SECTIONS:
            _render_section(body, title, _str_list(brief, key), p, scale)
        request = str(brief.get("your_request", "")).strip()
        _render_section(body, "Your task", [request] if request else [], p, scale)
        _render_section(body, "Include in your message",
                        _str_list(brief, "must_include"), p, scale)

    if on_start is not None:
        bar = dialogs.action_bar(win)

        def _do_start() -> None:
            win.destroy()
            on_start()

        start_btn = dialogs.button(bar, t("team_brief.start_btn", "Start"),
                                   _do_start, variant="success", scale=scale)
        start_btn.pack(side=tk.RIGHT, padx=8, pady=8)
        if brief is None:
            start_btn.config(state=tk.DISABLED)
        dialogs.button(bar, t("team_brief.back_btn", "Back"), win.destroy,
                       variant="ghost", scale=scale).pack(side=tk.RIGHT, pady=8)

    dialogs.retint_default_bg(win, p["surface"])
    dialogs.place_window(win, parent, width=520, height=640, scale=scale,
                         min_size=(380, 320))
    if modal:
        win.grab_set()
    return win
