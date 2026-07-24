"""The one shared "add your free Gemini key" surface.

Every demo→live conversion point (feedback banner, locked tabs, the decision
screen, the warm-up-summary link, the demo-aware dashboard hero) renders the
same key-entry body and reports the same ``unlock_success`` telemetry with a
``source=`` so conversion can be attributed. See ONBOARDING_POST_DEMO_FLOW.md
§3.4. ``PreferencesWindow`` is unrelated — it stays the settings surface, not
a conversion target.
"""
from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import ttk
from typing import Callable, Optional

from app.i18n import t
from app.ui import dialogs, theme


def render_unlock_body(
    container: tk.Widget,
    *,
    everyday: bool = False,
    source: str = "unknown",
    scale: float = 1.0,
    on_activated: Optional[Callable[[], None]] = None,
) -> None:
    """Pack the key-entry body (copy, get-key link, entry, activate button)
    into ``container``. Calls ``on_activated()`` once a valid key is
    persisted and the backend settings are switched to Gemini."""
    from app import api_keys

    p = theme.PALETTE
    tk.Label(
        container,
        text=(t("unlock.body_everyday",
                   "The typed demo uses no live AI audio. Your own free Google Gemini key "
                   "unlocks live conversation, everyday speaking feedback, pronunciation "
                   "coaching, and natural listen-and-repeat alternatives on your real voice.")
              if everyday else
              t("unlock.body",
                   "The demo uses a scripted patient with no AI. Your own free Google "
                   "Gemini key unlocks live AI voice, clinical scoring, targeted "
                   "corrections, a SOAP note, and senior-attending rephrasings — all on "
                   "your real voice. It takes about a minute and costs a fraction of a "
                   "cent per session.")),
        font=theme.font(10), bg=p["surface"], fg=p["text"],
        wraplength=460, justify=tk.LEFT,
    ).pack(anchor="w", pady=(0, 14))

    ttk.Button(
        container, text=t("unlock.get_key", "Get a free key (opens Google AI Studio)"),
        command=lambda: webbrowser.open("https://aistudio.google.com/app/apikey"),
    ).pack(anchor="w")

    tk.Label(container, text=t("unlock.key_label", "Paste your Gemini key:"),
             font=theme.font(10, "bold"), bg=p["surface"], fg=p["text"]).pack(
        anchor="w", pady=(14, 2))
    key_var = tk.StringVar()
    entry = tk.Entry(container, textvariable=key_var, font=theme.font(10),
                     width=48, show="•")
    entry.pack(anchor="w")
    status = tk.Label(container, text="", font=theme.font(9), bg=p["surface"],
                      fg=p["success"], wraplength=460, justify=tk.LEFT)
    status.pack(anchor="w", pady=(6, 0))

    def activate() -> None:
        key = key_var.get().strip()
        if not api_keys.looks_like_gemini_key(key):
            status.config(fg=p["danger"], text=t(
                "unlock.invalid",
                "That doesn't look like a valid key — it should be a long token, "
                "often starting with 'AIza'."))
            return
        api_keys.apply_and_persist({"GEMINI_API_KEY": key}, source="unlock_sheet")
        try:
            from app.db.queries import set_setting
            set_setting("voice_backend", "gemini")
            set_setting("feedback_backend", "gemini")
        except Exception:
            pass
        status.config(fg=p["success"], text=t(
            "unlock.success", "Key activated!"))

        try:
            from app import telemetry
            telemetry.track("unlock_success", source=(source or "unknown")[:24])
        except Exception:
            pass

        entry.config(state=tk.DISABLED)
        activate_btn.config(state=tk.DISABLED)
        if on_activated:
            on_activated()

    activate_btn = ttk.Button(container, text=t("unlock.activate", "Activate"),
                              command=activate)
    activate_btn.pack(anchor="w", pady=(10, 0))
    entry.bind("<Return>", lambda _e: activate())
    entry.focus_set()


def open_unlock_dialog(
    parent: tk.Widget, *, everyday: bool = False, source: str = "banner",
    offer_bridge: bool = True,
) -> tk.Toplevel:
    """Standalone popup wrapping :func:`render_unlock_body`. Used by the
    feedback banner, locked-tab cards, and the warm-up-summary link."""
    from app import telemetry
    try:
        telemetry.track("demo_unlock_click", source=(source or "unknown")[:24])
    except Exception:
        pass

    scale = dialogs.dpi_scale(parent.winfo_toplevel())
    dlg = tk.Toplevel(parent)
    dlg.title(t("unlock.title", "Unlock the full app"))
    dlg.resizable(False, False)
    dlg.grab_set()

    # R2-6: the 600ms-later continuation must not depend on `parent` (or
    # `dlg`) still existing — when `parent` is itself a Toplevel (e.g. the
    # feedback window), the OS window-manager close button can destroy it
    # even while this dialog holds a Tk grab, which would try to parent the
    # bridge dialog on dead widgets. Anchor the continuation on the true Tk
    # root instead, which outlives any single popup.
    try:
        anchor = parent._root()
    except Exception:
        anchor = parent

    dialogs.banner(dlg, scale, t("unlock.title", "Unlock the full app"))
    p = theme.PALETTE
    body = tk.Frame(dlg, bg=p["surface"], padx=int(24 * scale), pady=int(18 * scale))
    body.pack(fill=tk.BOTH, expand=True)

    def _on_activated() -> None:
        from app.ui import app_bridge
        app_bridge.refresh_after_unlock(anchor)

        def _continue() -> None:
            try:
                dlg.destroy()
            except Exception:
                pass
            if offer_bridge:
                try:
                    show_post_unlock_bridge(anchor)
                except Exception:
                    pass

        anchor.after(600, _continue)

    render_unlock_body(body, everyday=everyday, source=source,
                       scale=scale, on_activated=_on_activated)
    dialogs.place_window(dlg, parent, 540, 420, scale=scale)
    return dlg


def show_post_unlock_bridge(parent: tk.Widget) -> None:
    """The real "unlocked" moment: offer the gentlest possible mic debut
    (the unscored live warm-up) instead of leaving success anticlimactic."""
    from app.ui import app_bridge

    scale = dialogs.dpi_scale(parent.winfo_toplevel())
    p = theme.PALETTE
    dlg = tk.Toplevel(parent)
    dlg.title(t("unlock.bridge_title", "You're unlocked! 🎉"))
    dlg.resizable(False, False)
    dlg.grab_set()

    dialogs.banner(dlg, scale, t("unlock.bridge_title", "You're unlocked! 🎉"),
                   subtitle=t("unlock.bridge_subtitle",
                              "Live AI voice, clinical scoring, and corrections are "
                              "ready on your own words."))
    body = tk.Frame(dlg, bg=p["surface"], padx=int(24 * scale), pady=int(18 * scale))
    body.pack(fill=tk.BOTH, expand=True)
    tk.Label(
        body,
        text=t("unlock.bridge_body",
               "Start with a relaxed, unscored live warm-up — same gentle pace as "
               "before, just with the AI actually hearing you this time."),
        font=theme.font(10), bg=p["surface"], fg=p["text"],
        wraplength=440, justify=tk.LEFT,
    ).pack(anchor="w", pady=(0, 16))

    def _start_warmup() -> None:
        dlg.destroy()
        app_bridge.start_live_warmup(parent)

    def _later() -> None:
        dlg.destroy()
        app_bridge.go_to_dashboard(parent)

    dialogs.button(
        body, t("unlock.bridge_primary", "Start your first live conversation →"),
        _start_warmup, variant="primary", scale=scale,
    ).pack(anchor="w")

    later_lbl = tk.Label(
        body, text=t("unlock.bridge_secondary", "Later — go to my dashboard"),
        font=theme.font(9, "underline"), bg=p["surface"], fg=p["text_muted"],
        cursor="hand2",
    )
    later_lbl.pack(anchor="w", pady=(10, 0))
    later_lbl.bind("<Button-1>", lambda _e: _later())

    dialogs.place_window(dlg, parent, 480, 300, scale=scale)
