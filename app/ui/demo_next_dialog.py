"""The decision screen — "Your demo results & what's next".

Shown when the user clicks the feedback window's primary demo action, and
automatically after the third demo case's feedback closes (frequency-guarded
by ``app.analysis.demo_tour.should_auto_show_decision``). One screen, three
ranked choices: unlock now, keep touring, or decide later. See
ONBOARDING_POST_DEMO_FLOW.md §3.3.
"""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

from app.analysis import demo_tour
from app.i18n import t
from app.ui import dialogs, theme


def show_demo_next_dialog(
    parent: tk.Widget,
    *,
    session: dict,
    analysis: dict,
    everyday: bool = False,
    on_try_another_demo: Optional[Callable[[], None]] = None,
) -> None:
    p = theme.PALETTE
    scale = dialogs.dpi_scale(parent.winfo_toplevel())
    completed = demo_tour.get_completed_demo_cases()
    done, total = demo_tour.tour_progress(completed)
    tour_complete = demo_tour.is_tour_complete(completed)

    dlg = tk.Toplevel(parent)
    dlg.title(t("demo_next.title", "Your demo results & what's next"))
    dlg.resizable(False, False)
    dlg.grab_set()

    def _record_choice(choice: str) -> None:
        demo_tour.mark_decision_shown(choice)
        try:
            from app import telemetry
            telemetry.track("post_demo_choice", choice=choice, tour_complete=tour_complete)
        except Exception:
            pass

    dlg.protocol("WM_DELETE_WINDOW", lambda: (_record_choice("C"), dlg.destroy()))

    if tour_complete:
        title = t("demo_next.complete_title", "Demo complete 🎉")
        subtitle = t("demo_next.complete_subtitle",
                     "You finished all 3 demo patients — nice work.")
    else:
        title = t("demo_next.title", "Your demo results & what's next")
        subtitle = t("demo_next.subtitle_progress",
                     "Patient {done} of {total} done.", done=done, total=total)
    dialogs.banner(dlg, scale, title, subtitle=subtitle)

    from app.ui.widgets import ScrollableFrame
    scroller = ScrollableFrame(dlg, bg=p["surface"])
    scroller.pack(fill=tk.BOTH, expand=True)
    body = scroller.scrollable_frame
    body.config(padx=int(24 * scale), pady=int(16 * scale))

    # ── 1. What you just did — real numbers ─────────────────────────────────
    fm = analysis.get("fluency_metrics") or {}
    intel = analysis.get("intelligibility") or {}
    words = fm.get("user_word_count")
    turns = session.get("learner_turn_count")
    grade = intel.get("grade")

    def _recap_line() -> str:
        recap = demo_tour.tour_recap_stats()
        return t(
            "demo_next.recap_stats",
            "{sessions} patients · {words} words · {minutes} minutes",
            sessions=recap.get("sessions", total), words=recap.get("words", 0),
            minutes=recap.get("minutes", 0),
        ) if recap.get("sessions") else ""

    if tour_complete:
        stat_line = _recap_line() or t(
            "demo_next.stat_fallback", "Your session was analyzed from your real words.")
    else:
        parts = []
        if words:
            parts.append(t("demo_next.stat_words", "{n} words spoken", n=words))
        if turns:
            parts.append(t("demo_next.stat_turns", "{n} turns", n=turns))
        if grade:
            parts.append(t("demo_next.stat_grade", "Intelligibility: {grade}", grade=grade))
        # R2-9: a user who typed very little would otherwise land on the
        # generic fallback sentence right at the flow's peak anchoring
        # moment — fall back to the tour-cumulative numbers instead, which
        # are almost always non-empty by the time this screen can show.
        stat_line = (
            "  ·  ".join(parts)
            or _recap_line()
            or t("demo_next.stat_fallback", "Your session was analyzed from your real words.")
        )

    stats_card = tk.Frame(body, bg="#dcfce7", highlightbackground="#bbf7d0",
                          highlightthickness=1)
    stats_card.pack(fill=tk.X, pady=(0, 12))
    tk.Label(stats_card, text=t("demo_next.stats_header", "✓ What you just did — real numbers"),
             font=theme.font(10, "bold"), bg="#dcfce7", fg="#166534").pack(
        anchor="w", padx=12, pady=(10, 2))
    tk.Label(stats_card, text=stat_line, font=theme.font(10), bg="#dcfce7",
             fg="#166534", wraplength=460, justify=tk.LEFT).pack(
        anchor="w", padx=12, pady=(0, 10))

    # ── 2. What the same session gives you with a key ───────────────────────
    tk.Label(body, text=t("demo_next.unlocks_header",
                           "The same session, with your free key:"),
             font=theme.font(10, "bold"), bg=p["surface"], fg=p["text"]).pack(
        anchor="w", pady=(4, 6))

    locked_items = [
        t("demo_next.unlock_voice", "Live AI voice that answers *your* words"),
        (t("demo_next.unlock_scores_everyday", "Everyday-speaking scores")
         if everyday else t("demo_next.unlock_scores", "Clinical scores")),
        t("demo_next.unlock_corrections", "Turn-by-turn corrections → Anki"),
        t("demo_next.unlock_soap", "SOAP note"),
        t("demo_next.unlock_shadowing", "Attending-level rewrites with audio"),
    ]
    for item in locked_items:
        row = tk.Frame(body, bg=p["surface"])
        row.pack(anchor="w", pady=1)
        tk.Label(row, text="🔓", font=theme.font(10), bg=p["surface"]).pack(side=tk.LEFT)
        tk.Label(row, text=f"  {item}", font=theme.font(9), bg=p["surface"],
                 fg=p["text"]).pack(side=tk.LEFT)

    tk.Frame(body, bg=p["border"], height=1).pack(fill=tk.X, pady=(14, 12))

    # ── 3. Unlock-now inline sheet (collapsed until requested) ──────────────
    # Packed empty (zero height) up front so it lands in reading order right
    # above its trigger button instead of at the end of the pack order,
    # which is where a pack() called later from inside the click handler
    # would otherwise land it (after the "next patient" / "decide later"
    # rows that get packed afterward).
    unlock_holder = tk.Frame(body, bg=p["surface"])
    unlock_holder.pack(fill=tk.X)

    def _show_unlock_inline() -> None:
        from app.ui import unlock_sheet, app_bridge
        _record_choice("A")
        for w in unlock_holder.winfo_children():
            w.destroy()
        unlock_holder.pack(fill=tk.X, pady=(0, 12))

        def _on_activated() -> None:
            app_bridge.refresh_after_unlock(parent)

            def _continue() -> None:
                try:
                    dlg.destroy()
                except Exception:
                    pass
                try:
                    unlock_sheet.show_post_unlock_bridge(parent)
                except Exception:
                    pass

            parent.after(500, _continue)

        unlock_sheet.render_unlock_body(
            unlock_holder, everyday=everyday, source="decision",
            scale=scale, on_activated=_on_activated,
        )
        dlg.update_idletasks()

    dialogs.button(
        body, t("demo_next.cta_unlock", "Unlock now — free key (60 sec)"),
        _show_unlock_inline, variant="primary", scale=scale,
    ).pack(fill=tk.X, pady=(0, 8))

    if not tour_complete and on_try_another_demo:
        left = total - done
        def _next_case() -> None:
            _record_choice("B")
            dlg.destroy()
            if on_try_another_demo:
                on_try_another_demo()

        dialogs.button(
            body, t("demo_next.cta_next", "Next demo patient ({n} left)", n=left),
            _next_case, variant="neutral", scale=scale,
        ).pack(fill=tk.X, pady=(0, 8))

    def _decide_later() -> None:
        from app.ui import app_bridge
        _record_choice("C")
        dlg.destroy()
        app_bridge.go_to_dashboard(parent)

    later_lbl = tk.Label(
        body, text=t("demo_next.cta_later", "I'll decide later"),
        font=theme.font(9, "underline"), bg=p["surface"], fg=p["text_muted"],
        cursor="hand2",
    )
    later_lbl.pack(pady=(2, 8))
    later_lbl.bind("<Button-1>", lambda _e: _decide_later())

    dialogs.place_window(dlg, parent, 560, 620, scale=scale, min_size=(480, 420))
