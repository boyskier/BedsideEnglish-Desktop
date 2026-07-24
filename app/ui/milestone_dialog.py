"""Milestone celebration dialog — shown right after a feedback window closes.

The engine (``app/analysis/milestones``) decides *what* to celebrate; this is
the moment itself: a short, warm dialog naming the achievement, with a
one-click "Save card image" that renders the shareable PNG. Everything is
best-effort — a celebration must never break the session flow it rides on.
"""
from __future__ import annotations

import tkinter as tk
from typing import Optional


def maybe_celebrate(parent: tk.Widget) -> bool:
    """Check for newly crossed milestones and celebrate them (if any).

    Returns True when a celebration was shown, so callers can avoid stacking
    other session-end moments (e.g. the tomorrow-mission toast) on top of it.
    """
    try:
        from app.analysis import milestones
        new = milestones.check_and_mark_new()
        if new:
            _show_dialog(parent, new)
            return True
    except Exception:
        pass
    return False


def _show_dialog(parent: tk.Widget, new: list[dict]) -> None:
    from app.i18n import t
    from app.ui import theme
    p = theme.PALETTE

    dlg = tk.Toplevel(parent)
    dlg.title(t("milestone.title", "Milestone unlocked!"))
    dlg.resizable(False, False)
    dlg.grab_set()

    tk.Frame(dlg, bg=p["accent"], height=6).pack(fill=tk.X)
    body = tk.Frame(dlg, bg=p["surface"], padx=28, pady=18)
    body.pack(fill=tk.BOTH, expand=True)

    tk.Label(body, text="🏆", font=("Segoe UI", 34), bg=p["surface"]).pack()
    tk.Label(body,
             text=t("milestone.headline", "Milestone unlocked!"),
             font=("Segoe UI", 14, "bold"), bg=p["surface"], fg=p["text"],
             ).pack(pady=(2, 8))

    for m in new:
        label = t(f"milestone.{m['id']}", m["label"])
        tk.Label(body, text=f"★  {label}",
                 font=("Segoe UI", 11), bg=p["surface"], fg=p["primary"],
                 wraplength=380, justify=tk.LEFT).pack(anchor="w", pady=2)

    tk.Label(body,
             text=t("milestone.subtext",
                    "Real spoken practice, session after session — that's exactly "
                    "how clinical English becomes automatic."),
             font=("Segoe UI", 9), bg=p["surface"], fg=p["text_muted"],
             wraplength=380, justify=tk.LEFT).pack(anchor="w", pady=(10, 12))

    btn_row = tk.Frame(body, bg=p["surface"])
    btn_row.pack(fill=tk.X)

    top = new[0]

    def _save_card():
        _save_milestone_card(dlg, top)

    tk.Button(btn_row,
              text=t("milestone.save_card_btn", "Save card image"),
              font=("Segoe UI", 10, "bold"),
              bg=p["accent"], fg=p["on_accent"],
              activebackground=p["accent_hover"],
              relief=tk.FLAT, cursor="hand2", padx=12, pady=6,
              command=_save_card).pack(side=tk.LEFT)
    tk.Button(btn_row,
              text=t("milestone.continue_btn", "Keep going"),
              font=("Segoe UI", 10, "bold"),
              bg=p["primary"], fg="#ffffff",
              activebackground=p["primary_dark"],
              relief=tk.FLAT, cursor="hand2", padx=14, pady=6,
              command=dlg.destroy).pack(side=tk.RIGHT)

    dlg.bind("<Return>", lambda _e: dlg.destroy())
    dlg.bind("<Escape>", lambda _e: dlg.destroy())

    # Auto-sized dialog: center it over the parent once its size is known.
    from app.ui import dialogs
    dialogs.place_window(dlg, parent)


def _save_milestone_card(parent: tk.Toplevel, milestone: dict) -> None:
    from tkinter import filedialog, messagebox
    from datetime import date
    from app.i18n import t

    path = filedialog.asksaveasfilename(
        defaultextension=".png",
        filetypes=[("PNG image", "*.png")],
        initialfile=f"medvoice-milestone-{milestone['id']}-{date.today().isoformat()}.png",
        title=t("share.image_dialog_title", "Save share card image"),
        parent=parent,
    )
    if not path:
        return
    try:
        from app.db.queries import get_lifetime_stats
        from app.export.share_card_image import render_milestone_card
        label = t(f"milestone.{milestone['id']}", milestone["label"])
        render_milestone_card(label, get_lifetime_stats(), path)
        messagebox.showinfo(
            t("share.image_saved_title", "Saved"),
            t("share.image_saved_body", "Share card image saved to {path}", path=path),
            parent=parent,
        )
    except Exception as exc:
        messagebox.showwarning(
            t("share.card_title", "Share Card"),
            t("share.image_failed", "Could not save the card image: {error}", error=exc),
            parent=parent,
        )
