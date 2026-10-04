"""UI-09 · Follow-up chart cards (docs/parity/specs/UI-09.md).

The same card renderer feeds two entry points — the pre-session briefing
screen and the mid-session chart sheet — exactly like Android's
`FollowUpChartCards` — so both always show identical content because they
both read straight from the session's own case JSON rather than duplicating
a rendering path.
"""
from __future__ import annotations

import tkinter as tk

from app.analysis.follow_up_flow import ENGLISH_SPEAKING_FOCUS
from app.i18n import t
from app.ui import dialogs, theme
from app.ui.widgets import ScrollableFrame

_LIST_SECTIONS = (
    ("Active problems", "active_problems"),
    ("Current medications", "current_medications"),
    ("Previous plan", "previous_plan"),
    ("Results/observations", "results_and_observations"),
    ("Today's tasks", "today_tasks"),
)


def _str_list(brief: dict, key: str) -> list[str]:
    values = brief.get(key)
    if not isinstance(values, list):
        return []
    return [str(v).strip() for v in values if str(v).strip()]


def render_follow_up_cards(parent: tk.Widget, case: dict) -> None:
    """Renders the header card + up to 6 conditional section cards into
    ``parent``. Every section is omitted outright when empty (§표시 정보) —
    never a blank card shell."""
    p = theme.PALETTE
    brief = case.get("clinician_brief")
    brief = brief if isinstance(brief, dict) else {}

    header = tk.Frame(parent, bg=p["brand_tint"])
    header.pack(fill=tk.X, padx=16, pady=(0, 8))
    inner = tk.Frame(header, bg=p["brand_tint"])
    inner.pack(fill=tk.X, padx=14, pady=12)

    name = str(case.get("patient_name") or "").strip()
    if name:
        tk.Label(inner, text=name, font=theme.font_title_medium(),
                 bg=p["brand_tint"], fg=p["text"], anchor="w").pack(fill=tk.X)

    demo_parts = [str(part) for part in (
        case.get("age"), case.get("gender"), case.get("follow_up_reason"),
    ) if str(part or "").strip()]
    if demo_parts:
        tk.Label(inner, text=" · ".join(demo_parts), font=theme.font(9),
                 bg=p["brand_tint"], fg=p["text_muted"], anchor="w").pack(
            fill=tk.X, pady=(2, 0))

    follow_up_type = str(case.get("follow_up_type") or "").strip()
    if follow_up_type:
        badge_text = follow_up_type.replace("_", " ").upper()
        tk.Label(inner, text=badge_text, font=theme.font(8, "bold"),
                 bg=p["surface"], fg=p["primary"]).pack(anchor="w", pady=(6, 0))

    prior_note = str(brief.get("prior_note") or "").strip()
    if prior_note:
        _card(parent, t("follow_up.prior_note_title", "Previous visit note"),
             [prior_note], bulleted=False)

    for title_key_default, key in _LIST_SECTIONS:
        items = _str_list(brief, key)
        if items:
            _card(parent, t(f"follow_up.section.{key}", title_key_default), items)


def _card(parent: tk.Widget, title: str, items: list[str], *, bulleted: bool = True) -> None:
    p = theme.PALETTE
    card = tk.Frame(parent, bg=p["surface_alt"])
    card.pack(fill=tk.X, padx=16, pady=6)
    inner = tk.Frame(card, bg=p["surface_alt"])
    inner.pack(fill=tk.X, padx=14, pady=10)
    tk.Label(inner, text=title, font=theme.font(10, "bold"), bg=p["surface_alt"],
             fg=p["text"], anchor="w").pack(fill=tk.X)
    for item in items:
        if bulleted:
            row = tk.Frame(inner, bg=p["surface_alt"])
            row.pack(fill=tk.X, pady=(4, 0))
            tk.Label(row, text="•", font=theme.font(10), bg=p["surface_alt"],
                     fg=p["primary"]).pack(side=tk.LEFT, anchor="n", padx=(0, 8))
            tk.Label(row, text=item, font=theme.font(10), bg=p["surface_alt"],
                     fg=p["text"], wraplength=420, justify=tk.LEFT,
                     anchor="w").pack(side=tk.LEFT, fill=tk.X, expand=True)
        else:
            tk.Label(inner, text=item, font=theme.font(10), bg=p["surface_alt"],
                     fg=p["text"], wraplength=440, justify=tk.LEFT,
                     anchor="w").pack(fill=tk.X, pady=(4, 0))


def render_english_plan_card(parent: tk.Widget, case: dict) -> None:
    """`FollowUpEnglishPlanCard` — renders nothing if there are no hints
    (§표시 정보: "힌트가 하나도 없으면 카드 자체가 렌더되지 않는다")."""
    hints = case.get("follow_up_hints")
    if not isinstance(hints, list):
        return
    entries = [h for h in hints if isinstance(h, dict)
              and str(h.get("question") or "").strip()]
    if not entries:
        return

    p = theme.PALETTE
    card = tk.Frame(parent, bg=p["surface_alt"])
    card.pack(fill=tk.X, padx=16, pady=6)
    inner = tk.Frame(card, bg=p["surface_alt"])
    inner.pack(fill=tk.X, padx=14, pady=10)
    for index, hint in enumerate(entries, start=1):
        category = str(hint.get("category") or "").strip() or "Question"
        question = str(hint.get("question") or "").strip()
        tk.Label(inner, text=f"{index}. {category}", font=theme.font(10, "bold"),
                 bg=p["surface_alt"], fg=p["primary"], anchor="w").pack(
            fill=tk.X, pady=(8 if index > 1 else 0, 0))
        tk.Label(inner, text=question, font=theme.font(10), bg=p["surface_alt"],
                 fg=p["text"], wraplength=420, justify=tk.LEFT, anchor="w").pack(
            fill=tk.X, pady=(2, 0))


def should_show_english_plan_in_session(case: dict) -> bool:
    """§세션 중 차트 시트 전용 레이아웃 3: only when the briefing's sticky
    toggle marked this attempt english_speaking."""
    return case.get("practice_focus") == ENGLISH_SPEAKING_FOCUS


def show_follow_up_chart_sheet(parent: tk.Misc, case: dict) -> tk.Toplevel:
    """`FollowUpChartSheet` — always non-modal (§데스크톱 구현 메모): the
    learner is meant to keep talking while referring to it, same principle
    as UI-10's brief and UI-11's SOAP reference."""
    win = tk.Toplevel(parent)
    p = theme.PALETTE
    win.title(t("follow_up.chart_sheet_title", "Chart review"))
    win.configure(bg=p["surface"])
    scale = dialogs.dpi_scale(win)

    dialogs.banner(win, scale, t("follow_up.chart_sheet_title", "Chart review"))

    body_wrap = ScrollableFrame(win, bg=p["surface"])
    body_wrap.pack(fill=tk.BOTH, expand=True)
    body = body_wrap.scrollable_frame

    render_follow_up_cards(body, case)
    if should_show_english_plan_in_session(case):
        render_english_plan_card(body, case)

    dialogs.retint_default_bg(win, p["surface"])
    dialogs.place_window(win, parent, width=480, height=620, scale=scale,
                         min_size=(380, 360))
    return win
