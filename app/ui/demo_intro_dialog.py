"""Demo intro dialog — shown before every typed-Demo session.

Lets the user pick from 3 scripted patient scenarios and sets expectations
clearly: typed input, real analysis, AI tabs locked until they add a key.
"""
import tkinter as tk
from tkinter import ttk
from typing import Optional

from app.i18n import t
from app.ui import theme


def show_demo_intro_dialog(parent: tk.Widget, default_case: str = "chest_pain") -> Optional[str]:
    """Show the case-picker dialog and return the selected case id, or None if cancelled."""
    result: list[Optional[str]] = [None]

    p = theme.PALETTE
    dlg = tk.Toplevel(parent)
    dlg.title(t("demo.intro_title", "Try the Demo — choose your patient"))
    dlg.resizable(True, True)
    dlg.grab_set()

    try:
        dpi = max(72, round(dlg.winfo_fpixels("1i")))
        scale = dpi / 96.0
    except Exception:
        scale = 1.0

    from app.ui import dialogs
    dialogs.place_window(dlg, parent, 540, 560, scale=scale)

    # ── Top banner ──────────────────────────────────────────────────────────
    banner = tk.Frame(dlg, bg=p["primary"], padx=int(20 * scale), pady=int(14 * scale))
    banner.pack(fill=tk.X)
    tk.Label(
        banner,
        text=t("demo.intro_title", "Try the Demo — choose your patient"),
        font=theme.font(13, "bold"),
        bg=p["primary"], fg="#ffffff",
    ).pack(anchor="w")

    # Three-feature summary row
    feat_row = tk.Frame(banner, bg=p["primary"])
    feat_row.pack(anchor="w", pady=(6, 0))
    for icon, key, fallback in [
        ("⌨", "demo.intro_feat_type", "You type"),
        ("🤖", "demo.intro_feat_scripted", "Patient is scripted"),
        ("📊", "demo.intro_feat_analysis", "Real English analysis"),
    ]:
        chip = tk.Frame(feat_row, bg="#1e40af", padx=int(8 * scale), pady=int(3 * scale))
        chip.pack(side=tk.LEFT, padx=(0, int(6 * scale)))
        tk.Label(
            chip,
            text=f"{icon}  {t(key, fallback)}",
            font=theme.font(9, "bold"),
            bg="#1e40af", fg="#bfdbfe",
        ).pack()

    # ── Case picker ─────────────────────────────────────────────────────────
    from app.ui.widgets import ScrollableFrame
    body_scroll = ScrollableFrame(dlg, bg=p["surface"])
    body_scroll.pack(fill=tk.BOTH, expand=True)
    body = body_scroll.scrollable_frame
    body.config(padx=int(20 * scale), pady=int(12 * scale))

    tk.Label(
        body,
        text=t("demo.intro_pick_label", "Pick a scenario:"),
        font=theme.font(10, "bold"),
        bg=p["surface"], fg=p["text"],
    ).pack(anchor="w", pady=(0, int(8 * scale)))

    from app.voice.mock_client import DEMO_CASES
    from app.analysis import demo_tour
    completed_ids = set(demo_tour.get_completed_demo_cases())
    selected_var = tk.StringVar(value=default_case)

    # Tour-length contract, set early (§3.2): "The demo tour is 3 short
    # patients (~10 min). After that, it's your real voice with your own
    # free key."
    tk.Label(
        body,
        text=t(
            "demo.intro_tour_contract",
            "The demo tour is {total} short patients (~10 min). After that, "
            "it's your real voice with your own free key.",
            total=len(DEMO_CASES),
        ),
        font=theme.font(9, "italic"),
        bg=p["surface"], fg=p["text_muted"],
        wraplength=int(480 * scale), justify=tk.LEFT,
    ).pack(anchor="w", pady=(0, int(10 * scale)))

    case_frames: dict[str, tk.Frame] = {}
    case_radios: dict[str, tk.Radiobutton] = {}

    def _paint_tree(widget: tk.Widget, bg: str) -> None:
        try:
            widget.config(bg=bg)
        except Exception:
            pass
        for child in widget.winfo_children():
            _paint_tree(child, bg)

    def _refresh_selection(*_):
        chosen = selected_var.get()
        for cid, frm in case_frames.items():
            bg = "#eff6ff" if cid == chosen else p["surface"]
            border = p["primary_bright"] if cid == chosen else p["border"]
            frm.config(highlightbackground=border)
            _paint_tree(frm, bg)

    for case in DEMO_CASES:
        cid = case["id"]
        frm = tk.Frame(
            body,
            bg=p["surface"],
            highlightthickness=2,
            highlightbackground=p["border"],
            padx=int(12 * scale), pady=int(8 * scale),
            cursor="hand2",
        )
        frm.pack(fill=tk.X, pady=(0, int(8 * scale)))
        case_frames[cid] = frm

        header_row = tk.Frame(frm, bg=p["surface"])
        header_row.pack(fill=tk.X)

        rb = tk.Radiobutton(
            header_row,
            variable=selected_var,
            value=cid,
            bg=p["surface"],
            activebackground="#eff6ff",
            command=_refresh_selection,
        )
        rb.pack(side=tk.LEFT)
        case_radios[cid] = rb

        played = cid in completed_ids
        tk.Label(
            header_row,
            text=f"{case['emoji']}  {case['label']}" + (
                "  " + t("demo.intro_played", "✓ Played") if played else ""),
            font=theme.font(10, "bold"),
            bg=p["surface"], fg=p["success"] if played else p["text"],
        ).pack(side=tk.LEFT, padx=(4, 0))

        tk.Label(
            frm,
            text=case["description"],
            font=theme.font(9),
            bg=p["surface"], fg=p["text"],
            wraplength=int(460 * scale), justify=tk.LEFT,
        ).pack(anchor="w", padx=(int(22 * scale), 0), pady=(2, 0))

        tk.Label(
            frm,
            text=f"Focus: {case['focus']}",
            font=theme.font(8, "italic"),
            bg=p["surface"], fg=p["text_muted"],
            wraplength=int(460 * scale), justify=tk.LEFT,
        ).pack(anchor="w", padx=(int(22 * scale), 0))

        # Clicking anywhere on the card selects it
        def _on_click(e, _cid=cid):
            selected_var.set(_cid)
            _refresh_selection()

        def _bind_card(widget: tk.Widget) -> None:
            try:
                widget.config(cursor="hand2")
            except Exception:
                pass
            widget.bind("<Button-1>", _on_click, add="+")
            for child in widget.winfo_children():
                _bind_card(child)

        _bind_card(frm)

    _refresh_selection()
    try:
        case_radios.get(default_case, next(iter(case_radios.values()))).focus_set()
    except (StopIteration, tk.TclError):
        pass

    # ── Upgrade hint ────────────────────────────────────────────────────────
    tk.Frame(body, bg=p["border"], height=1).pack(fill=tk.X, pady=(4, int(10 * scale)))
    tk.Label(
        body,
        text=t(
            "demo.intro_upgrade_hint",
            "💡 Adding your free Gemini key unlocks live AI voice + full clinical feedback on your real spoken words.",
        ),
        font=theme.font(9),
        bg=p["surface"], fg=p["text_muted"],
        wraplength=int(480 * scale), justify=tk.LEFT,
    ).pack(anchor="w")

    # ── Buttons ─────────────────────────────────────────────────────────────
    btn_row = tk.Frame(dlg, bg=p["surface"], padx=int(20 * scale), pady=int(14 * scale))
    btn_row.pack(fill=tk.X, side=tk.BOTTOM)

    def _cancel():
        dlg.destroy()

    def _start():
        result[0] = selected_var.get()
        dlg.destroy()

    tk.Button(
        btn_row,
        text=t("demo.intro_cancel_btn", "Cancel"),
        font=theme.font(10),
        bg=p["surface"], fg=p["text_muted"],
        relief=tk.FLAT, cursor="hand2",
        padx=int(12 * scale), pady=int(6 * scale),
        command=_cancel,
    ).pack(side=tk.LEFT)

    tk.Button(
        btn_row,
        text=t("demo.intro_start_btn", "Start Demo →"),
        font=theme.font(11, "bold"),
        bg=p["primary"], fg="#ffffff",
        activebackground=p["primary_dark"],
        relief=tk.FLAT, cursor="hand2",
        padx=int(16 * scale), pady=int(8 * scale),
        command=_start,
    ).pack(side=tk.RIGHT)

    dlg.bind("<Return>", lambda _e: _start())
    dlg.bind("<Escape>", lambda _e: _cancel())

    parent.winfo_toplevel().wait_window(dlg)
    return result[0]
