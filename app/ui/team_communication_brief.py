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
                        p: dict, scale: float, wrap: int = 440) -> None:
    card = tk.Frame(parent, bg=p["surface"], highlightbackground=p["border"],
                    highlightthickness=1)
    card.pack(fill=tk.X, padx=16, pady=(16, 8))
    inner = tk.Frame(card, bg=p["surface"])
    inner.pack(fill=tk.X, padx=int(14 * scale), pady=int(12 * scale))

    title = str(brief.get("title", "")).strip()
    if title:
        tk.Label(inner, text=title, font=theme.font_title_large(), bg=p["surface"],
                 fg=p["text"], wraplength=wrap, justify=tk.LEFT, anchor="w").pack(
            fill=tk.X)

    task_line = " · ".join(part for part in (task, urgency.upper()) if part)
    if task_line:
        tk.Label(inner, text=task_line, font=theme.font_label_large(),
                 bg=p["surface"], fg=p["primary"], anchor="w").pack(
            fill=tk.X, pady=(4, 0))

    patient = str(brief.get("patient", "")).strip()
    if patient:
        tk.Label(inner, text=patient, font=theme.font(10, "bold"), bg=p["surface"],
                 fg=p["text"], wraplength=wrap, justify=tk.LEFT, anchor="w").pack(
            fill=tk.X, pady=(4, 0))

    location = str(brief.get("location", "")).strip()
    if location:
        tk.Label(inner, text=location, font=theme.font(9), bg=p["surface"],
                 fg=p["text_muted"], wraplength=wrap, justify=tk.LEFT,
                 anchor="w").pack(fill=tk.X, pady=(2, 0))


def _render_section(parent: tk.Widget, title: str, items: list[str], p: dict,
                    scale: float, wrap: int = 400) -> None:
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
                 fg=p["text"], wraplength=wrap, justify=tk.LEFT, anchor="w").pack(
            side=tk.LEFT, fill=tk.X, expand=True)


def show_team_communication_brief(
    parent: tk.Misc,
    case: dict | None,
    *,
    on_start: Optional[Callable[[], None]] = None,
    modal: bool = True,
    can_start: bool = True,
    blocked_reason: Optional[str] = None,
) -> tk.Toplevel:
    """Open the brief sheet.

    ``on_start`` present = the pre-session flow (Start/Back visible, Start
    disabled without a usable brief). ``on_start=None`` = the in-session
    reference reopen (no action buttons); pass ``modal=False`` for that case
    so the learner can keep talking while it's open.

    ``can_start=False`` keeps Start disabled and shows ``blocked_reason`` above
    the action bar — Android's ``canStart``/``blockedReason``: the keyless demo
    backend only knows its three scripted patients, so a Nursing scenario
    started from it would never get a reply.

    The same sheet serves the Nursing track (its cases author the identical
    ``team_brief`` block): the title, subtitle and task-list heading then come
    from :mod:`app.analysis.nursing_track`.
    """
    from app.analysis import nursing_track
    from app.ui.nursing_i18n import tr

    win = tk.Toplevel(parent)
    p = theme.PALETTE
    win.configure(bg=p["surface"])
    scale = dialogs.dpi_scale(win)

    brief = _extract_brief(case)
    case_root = case if isinstance(case, dict) else {}
    case_type = (brief or {}).get("case_type", "")
    nursing = nursing_track.is_nursing_case(case_root)
    if case_type == "skill_drill":
        header_title = t("team_brief.title_skill_drill", "Communication skill drill")
    elif nursing or case_type in ("oet_roleplay", "interview"):
        header_title = tr(nursing_track.brief_heading(case_root))
    else:
        header_title = t("team_brief.title_default", "Team handoff brief")
    if case_type == "oet_roleplay":
        subtitle = nursing_track.brief_subtitle(case_root, translate=tr)
    else:
        subtitle = t("team_brief.subtitle",
                     "Keep this brief open during the conversation.")
    win.title(header_title if nursing
              else t("team_brief.window_title", "Team Communication Brief"))
    # A nursing card carries more text than a handoff brief (an OET card is a
    # full role-play card), so its sheet is wider. Text wraps to the sheet's
    # real width: the fixed 440 px wrap left half the sheet empty on a
    # high-DPI display.
    sheet_width = 640 if nursing else 520
    header_wrap = int((sheet_width - 80) * scale)
    section_wrap = int((sheet_width - 120) * scale)
    banner = dialogs.banner(win, scale, header_title, subtitle=subtitle)
    for child in banner.winfo_children():
        # The shared banner wraps its subtitle at 520 px — wider than this
        # sheet's text area, which clipped the OET exam-format line.
        if isinstance(child, tk.Label) and child.cget("text") == subtitle:
            child.config(wraplength=int((sheet_width - 48) * scale))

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
        _render_header_card(body, brief, task, urgency, p, scale, header_wrap)

        situation = str(brief.get("situation", "")).strip()
        _render_section(body, "Situation", [situation] if situation else [], p, scale,
                        section_wrap)
        for title, key in _LIST_SECTIONS:
            _render_section(body, title, _str_list(brief, key), p, scale, section_wrap)
        request = str(brief.get("your_request", "")).strip()
        _render_section(body, "Your task", [request] if request else [], p, scale,
                        section_wrap)
        _render_section(body, nursing_track.must_include_heading(case_root),
                        _str_list(brief, "must_include"), p, scale, section_wrap)

    win.brief_start_button = None  # type: ignore[attr-defined]
    win.brief_blocked_label = None  # type: ignore[attr-defined]
    if on_start is not None:
        bar = dialogs.action_bar(win)
        if not can_start and blocked_reason:
            # Packed after the bar with side=BOTTOM, so it sits just above it —
            # outside the scrolling body, where a long brief could hide it.
            blocked = tk.Label(win, text=tr(blocked_reason), font=theme.font(9, "bold"),
                               bg=p["danger_container"], fg=p["danger_strong"],
                               wraplength=int((sheet_width - 60) * scale), justify=tk.LEFT,
                               anchor="w", padx=int(16 * scale), pady=int(8 * scale))
            blocked.pack(fill=tk.X, side=tk.BOTTOM)
            win.brief_blocked_label = blocked  # type: ignore[attr-defined]

        def _do_start() -> None:
            win.destroy()
            on_start()

        start_btn = dialogs.button(bar, t("team_brief.start_btn", "Start"),
                                   _do_start, variant="success", scale=scale)
        start_btn.pack(side=tk.RIGHT, padx=8, pady=8)
        if brief is None or not can_start:
            start_btn.config(state=tk.DISABLED)
        win.brief_start_button = start_btn  # type: ignore[attr-defined]
        dialogs.button(bar, t("team_brief.back_btn", "Back"), win.destroy,
                       variant="ghost", scale=scale).pack(side=tk.RIGHT, pady=8)

    dialogs.retint_default_bg(win, p["surface"])
    dialogs.place_window(win, parent, width=sheet_width, height=640, scale=scale,
                         min_size=(380, 320))
    if modal:
        win.grab_set()
    return win
