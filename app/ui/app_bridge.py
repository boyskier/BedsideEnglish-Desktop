"""Best-effort navigation back into MainWindow from a Toplevel popup.

Popups (feedback window, decision screen, unlock sheet) are built without a
direct MainWindow reference. ``MainWindow`` stamps itself on the Tk root as
``medvoice_app`` so any widget can reach it via ``winfo_toplevel()`` — a
callback, not a restart.
"""
from __future__ import annotations

import tkinter as tk
from typing import Optional


def get_app(widget: tk.Misc) -> Optional[object]:
    try:
        # ``winfo_toplevel()`` returns the *nearest* Toplevel — itself, if
        # ``widget`` already is one (a popup calling this from its own
        # Toplevel) — not the true Tk root. ``_root()`` walks the master
        # chain all the way up regardless of how many Toplevels are nested.
        return widget._root().medvoice_app
    except Exception:
        return None


def go_to_dashboard(widget: tk.Misc) -> None:
    app = get_app(widget)
    if not app:
        return
    try:
        app._select_tab(app.dashboard_tab)
    except Exception:
        pass


def refresh_after_unlock(widget: tk.Misc) -> None:
    """Reveal advanced tabs (if still locked) and refresh the dashboard so
    demo framing disappears immediately after a key is activated."""
    app = get_app(widget)
    if not app:
        return
    try:
        app._manual_unlock_modes()
    except Exception:
        pass
    try:
        app.dashboard_tab.refresh()
    except Exception:
        pass


def start_live_warmup(widget: tk.Misc) -> bool:
    """Route to, and start, the unscored live warm-up — the gentlest first
    mic moment right after a key is activated."""
    app = get_app(widget)
    if not app:
        return False
    try:
        app.encounter_tab.select_case("foundations", "warmup_chat")
        app._go_to_encounter()
        app.root.after(200, app.encounter_tab.start_session_if_ready)
        return True
    except Exception:
        return False
