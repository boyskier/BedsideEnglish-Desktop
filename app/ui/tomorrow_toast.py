"""Session-end "see you tomorrow" toast — the D1 retention hook.

The moment a user finishes their first analyzed session of the day is the one
moment the product has their attention *and* a concrete reason to return: the
streak they just secured and the mission that will be waiting. This toast names
both, once per day, right after the feedback window closes.

Design constraints:
* **Non-modal and self-dismissing** — it must never gate the session flow or
  compete with the milestone/check-in dialogs (the caller skips it entirely
  when a milestone celebration just fired).
* **Once per calendar day** — the second session of the day earns silence, not
  a repeat nudge.
* Best-effort everywhere: a toast that errors must never break session end.
"""
from __future__ import annotations

_AUTO_CLOSE_MS = 12_000


def should_show(milestone_shown: bool, today_iso: str, last_shown_date_iso: str) -> bool:
    """Whether the toast should fire: not already today, no milestone on screen.

    A milestone celebration wins — one moment, one message. The caller does not
    mark the toast shown in that case, so a later session today can still nudge.

    Split out of :func:`maybe_show` so the decision is testable without a
    Toplevel and a database; pinned against the Android port by
    tests/golden/vectors/tomorrow_toast.golden.json (ledger LOG-28).
    """
    if milestone_shown:
        return False
    return last_shown_date_iso != today_iso


def build_toast_content(
    streak: int,
    mission_title: str | None,
    is_demo_backend: bool,
    demo_tour_complete: bool = False,
    next_demo_case_label: str | None = None,
) -> dict:
    """Build the toast's text: headline, optional subline, footer.

    Demo mode speaks demo truth: a scripted patient waiting, or — once the tour
    is finished — the unlock message, never a live-only mission preview the demo
    cannot deliver.
    """
    from app.i18n import t

    if streak <= 1:
        headline = t("toast.day_one",
                     "🔥 Day 1 done — come back tomorrow to make it a streak!")
    else:
        headline = t("toast.streak_secured",
                     "🔥 {n}-day streak secured — tomorrow makes it {next}!",
                     n=streak, next=streak + 1)

    subline = None
    if is_demo_backend:
        if demo_tour_complete:
            subline = t("toast.demo_unlock",
                        "Ready for live AI voice? Add your free key any time — "
                        "about a minute.")
        elif (next_demo_case_label or "").strip():
            subline = t("toast.demo_next_patient",
                        "{label} is waiting — 2 minutes", label=next_demo_case_label)
    else:
        title = (mission_title or "").strip()
        if title:
            subline = t("toast.tomorrow_mission",
                        "Tomorrow's 5-minute mission: {title}", title=title)

    return {
        "headline": headline,
        "subline": subline,
        "footer": t("toast.see_you",
                    "It'll be one click on the Dashboard. See you tomorrow!"),
    }


def maybe_show(parent, milestone_shown: bool = False,
               dev_mode: bool = False) -> bool:
    """Show the toast if it hasn't been shown today. Returns True if shown."""
    try:
        from datetime import date
        from app.db.queries import get_setting, set_setting
        today = date.today().isoformat()
        if not should_show(milestone_shown, today,
                           get_setting("tomorrow_toast_date") or ""):
            return False

        from app.db.queries import get_streak, get_tomorrow_mission_preview
        streak = get_streak()
        preview = get_tomorrow_mission_preview() or {}
        set_setting("tomorrow_toast_date", today)

        if not dev_mode:
            try:
                from app import telemetry
                telemetry.track("retention_nudge", kind="tomorrow_preview",
                                streak=streak)
            except Exception:
                pass

        _show_toast(parent, streak, preview)
        return True
    except Exception:
        return False


def _show_toast(parent, streak: int, preview: dict) -> None:
    import tkinter as tk

    from app.i18n import t
    from app.ui import theme
    p = theme.PALETTE

    root = parent.winfo_toplevel()
    toast = tk.Toplevel(root)
    toast.overrideredirect(True)
    try:
        toast.attributes("-topmost", True)
    except Exception:
        pass

    outer = tk.Frame(toast, bg=p["primary"], padx=2, pady=2)
    outer.pack(fill=tk.BOTH, expand=True)
    body = tk.Frame(outer, bg=p["surface"], padx=18, pady=14)
    body.pack(fill=tk.BOTH, expand=True)

    from app.db.queries import get_setting
    is_demo = get_setting("voice_backend", "gemini") == "demo"
    tour_complete = False
    next_case_label = None
    if is_demo:
        from app.analysis import demo_tour
        tour_complete = demo_tour.is_tour_complete()
        if not tour_complete:
            from app.voice.mock_client import DEMO_CASES
            next_id = demo_tour.get_first_unseen_demo_case_id()
            next_case = next((c for c in DEMO_CASES if c["id"] == next_id), None)
            next_case_label = next_case["label"] if next_case else None

    content = build_toast_content(
        streak=streak,
        mission_title=preview.get("title"),
        is_demo_backend=is_demo,
        demo_tour_complete=tour_complete,
        next_demo_case_label=next_case_label,
    )

    tk.Label(body, text=content["headline"], font=("Segoe UI", 11, "bold"),
             bg=p["surface"], fg=p["text"], wraplength=360,
             justify=tk.LEFT).pack(anchor="w")

    if content["subline"]:
        tk.Label(body, text=content["subline"],
                 font=("Segoe UI", 10), bg=p["surface"], fg=p["primary"],
                 wraplength=360, justify=tk.LEFT).pack(anchor="w", pady=(6, 0))

    tk.Label(body, text=content["footer"],
             font=("Segoe UI", 9), bg=p["surface"], fg=p["text_muted"],
             wraplength=360, justify=tk.LEFT).pack(anchor="w", pady=(6, 0))

    # Bottom-right of the main window, above any status bar.
    toast.update_idletasks()
    try:
        x = root.winfo_rootx() + root.winfo_width() - toast.winfo_reqwidth() - 24
        y = root.winfo_rooty() + root.winfo_height() - toast.winfo_reqheight() - 48
        toast.geometry(f"+{max(0, x)}+{max(0, y)}")
    except Exception:
        pass

    def _dismiss(_e=None):
        try:
            toast.destroy()
        except Exception:
            pass

    for w in (toast, outer, body, *body.winfo_children()):
        w.bind("<Button-1>", _dismiss)
    toast.after(_AUTO_CLOSE_MS, _dismiss)
