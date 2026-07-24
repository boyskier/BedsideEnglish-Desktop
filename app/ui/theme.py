"""Centralized visual theme — the single source of truth for the app's look.

Phase 1 / cross-cutting UI modernization. Before this module the brand colors
(the blue/amber/green of the onboarding wizard and dashboard hero) were copy-
pasted as hex literals across every screen, where they slowly drift apart. This
collects them in ONE place so new code references named colors, and it applies a
modern, flat, *cross-platform-consistent* ttk style app-wide.

Design choices
--------------
* **No new dependency.** Built on the stdlib ``clam`` ttk theme (the most
  stylable built-in), so Windows, macOS and Linux builds look intentional and
  identical rather than each falling back to a different native default — this
  matters now that Phase 2 ships macOS/Linux installers.
* **Zero behavioral risk.** Existing hard-coded hex keeps working; this only
  gives new code a vocabulary and upgrades the *ttk* widgets (buttons, notebook
  tabs, comboboxes, scrollbars) that previously used the dated platform look.
* **Accessibility preserved.** Honors the existing font-scale and high-contrast
  settings (the logic moved here from MainWindow, unchanged in behavior).
"""
from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk

# ── Brand palette ─────────────────────────────────────────────────────────────
# Names, not raw hex, are what call sites should use: theme.PALETTE["accent"].
# The values live in ``app.brand`` (tkinter-free) so headless code like the PNG
# share-card renderer can use them too; this re-export keeps ``theme.PALETTE``
# the canonical spelling for UI call sites.
from app.brand import PALETTE

# ttk style names exposed so call sites get a colored button without re-deriving
# the palette: ttk.Button(parent, text="Go", style=theme.PRIMARY_BUTTON).
PRIMARY_BUTTON = "Primary.TButton"
ACCENT_BUTTON = "Accent.TButton"
SUCCESS_BUTTON = "Success.TButton"
CARD_FRAME = "Card.TFrame"
HEADER_LABEL = "Header.TLabel"
STATUS_LABEL = "Status.TLabel"


def default_font_family() -> str:
    """The UI font family for the current OS.

    The rest of the app hard-codes "Segoe UI" in raw ``tk`` widgets (it falls
    back gracefully off-Windows); the modern ttk layer uses the native family so
    macOS/Linux builds don't look out of place.
    """
    if sys.platform == "darwin":
        return "Helvetica Neue"
    if sys.platform.startswith("win"):
        return "Segoe UI"
    return "DejaVu Sans"


def font(size: int, weight: str | None = None) -> tuple:
    """Convenience tuple for the brand font family at ``size`` (+ optional weight)."""
    fam = default_font_family()
    return (fam, size, weight) if weight else (fam, size)


def _pick_base_theme(style: ttk.Style) -> None:
    """Prefer the flat, fully-stylable ``clam`` theme; fall back if absent."""
    available = style.theme_names()
    for preferred in ("clam", "alt", "default", "vista", "winnative"):
        if preferred in available:
            try:
                style.theme_use(preferred)
            except tk.TclError:
                continue
            return


def apply(root: tk.Misc, *, scale: float = 1.0, high_contrast: bool = False) -> ttk.Style:
    """Configure ttk styles + base fonts on ``root`` and return the Style.

    ``scale`` is the user's font-scale preference (0.85–1.35); ``high_contrast``
    swaps to a black-on-white palette for low-vision users. Safe to call again
    after either preference changes.
    """
    style = ttk.Style(root)
    _pick_base_theme(style)

    # DPI-aware row height so Treeview rows don't overlap on high-DPI screens.
    try:
        dpi = max(72, round(root.winfo_fpixels("1i")))
        dpi_scale = dpi / 96.0
    except Exception:
        dpi_scale = 1.0

    scale = max(0.85, min(1.35, scale))
    base = max(8, round(10 * scale))
    small = max(8, round(9 * scale))
    header = max(9, round(11 * scale))
    fam = default_font_family()
    row_height = int(24 * dpi_scale * scale)

    # Default font for raw tk widgets created without an explicit font.
    root.option_add("*Font", (fam, base))

    p = PALETTE
    style.configure(".", font=(fam, base))
    style.configure("TFrame", background=p["bg"])
    style.configure("Card.TFrame", background=p["surface"])
    style.configure("TLabel", background=p["bg"], foreground=p["text"], font=(fam, base))
    style.configure("Header.TLabel", font=(fam, header, "bold"),
                    background=p["bg"], foreground=p["text"])
    # Status labels live on the white session control bar.
    style.configure("Status.TLabel", font=(fam, small),
                    background=p["surface"], foreground=p["text_muted"])

    style.configure("Treeview", font=(fam, base), rowheight=row_height,
                    background=p["surface"], fieldbackground=p["surface"],
                    foreground=p["text"], borderwidth=0)
    style.configure("Treeview.Heading", font=(fam, small, "bold"),
                    background="#f3f4f6", foreground=p["text_muted"],
                    relief="flat", padding=[8, 6])
    style.map("Treeview.Heading", background=[("active", p["border"])])
    style.map("Treeview",
              background=[("selected", p["info_bg"])],
              foreground=[("selected", p["text"])])

    style.configure("TNotebook", background=p["bg"], borderwidth=0)
    style.configure("TNotebook.Tab", padding=[14, 7], font=(fam, base))
    style.map("TNotebook.Tab",
              background=[("selected", p["surface"]), ("!selected", p["bg"])],
              foreground=[("selected", p["primary"]), ("!selected", p["text_muted"])])

    # Header-less notebook: the main window drives it from the sidebar, so the
    # tab strip itself is hidden (an empty layout removes the Tab element).
    style.configure("Hidden.TNotebook", background=p["bg"], borderwidth=0)
    try:
        style.layout("Hidden.TNotebook.Tab", [])
    except tk.TclError:
        pass

    # Neutral default button: white chip with a hairline border + hover tint
    # (replaces the raised gray platform default).
    style.configure("TButton", font=(fam, base), padding=[10, 5],
                    background=p["surface"], foreground=p["text"],
                    bordercolor="#d1d5db", lightcolor=p["border"],
                    darkcolor=p["border"], relief="flat", focusthickness=2,
                    focuscolor=p["primary_bright"])
    style.map("TButton",
              background=[("disabled", p["bg"]), ("pressed", p["border"]),
                          ("active", "#f3f4f6")],
              foreground=[("disabled", p["text_subtle"])],
              bordercolor=[("active", "#9ca3af")],
              relief=[("pressed", "flat"), ("!pressed", "flat")])

    # Inputs: white fields, hairline borders, brand-blue focus ring.
    style.configure("TCombobox", padding=[8, 3], fieldbackground=p["surface"],
                    background=p["surface"], foreground=p["text"],
                    bordercolor=p["border"], lightcolor=p["surface"],
                    darkcolor=p["surface"], arrowcolor=p["text_muted"])
    style.map("TCombobox",
              fieldbackground=[("disabled", p["bg"]), ("readonly", p["surface"])],
              foreground=[("disabled", p["text_subtle"])],
              bordercolor=[("focus", p["primary_bright"])])
    root.option_add("*TCombobox*Listbox.background", p["surface"])
    root.option_add("*TCombobox*Listbox.foreground", p["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", p["primary_bright"])
    root.option_add("*TCombobox*Listbox.selectForeground", p["on_primary"])

    style.configure("TEntry", padding=[8, 3], fieldbackground=p["surface"],
                    foreground=p["text"], bordercolor=p["border"],
                    lightcolor=p["surface"], darkcolor=p["surface"])
    style.map("TEntry", bordercolor=[("focus", p["primary_bright"])])

    # Slim, flat scrollbars.
    for sb in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(sb, background="#cbd5e1", troughcolor=p["bg"],
                        bordercolor=p["bg"], arrowcolor=p["text_muted"],
                        lightcolor="#cbd5e1", darkcolor="#cbd5e1", relief="flat")
        style.map(sb, background=[("active", "#94a3b8")])

    # Flat, grip-less paned-window sashes: the clam default draws a dotted
    # 3D grip that reads as 1990s chrome between the modern flat panels.
    style.configure("TPanedwindow", background=p["bg"])
    try:
        style.configure("Sash", sashthickness=6, gripcount=0, sashrelief="flat")
    except tk.TclError:
        pass

    style.configure("Horizontal.TScale", troughcolor=p["border"],
                    background=p["surface"], lightcolor=p["surface"],
                    darkcolor=p["surface"], bordercolor=p["border"])

    # Brand-colored button variants (used by new/migrated call sites).
    for name, bg, hover, fg in (
        (PRIMARY_BUTTON, p["primary_bright"], p["primary_hover"], p["on_primary"]),
        (ACCENT_BUTTON, p["accent"], p["accent_hover"], p["on_accent"]),
        (SUCCESS_BUTTON, p["success"], p["success_hover"], p["on_primary"]),
    ):
        style.configure(name, font=(fam, base, "bold"), padding=[14, 7],
                        background=bg, foreground=fg, relief="flat",
                        borderwidth=0, bordercolor=bg, lightcolor=bg,
                        darkcolor=bg, focusthickness=2,
                        focuscolor=(p["on_accent"] if name == ACCENT_BUTTON
                                    else p["on_primary"]))
        style.map(name,
                  background=[("disabled", p["border"]), ("active", hover),
                              ("pressed", hover)],
                  foreground=[("disabled", p["text_muted"])],
                  bordercolor=[("disabled", p["border"])],
                  lightcolor=[("disabled", p["border"])],
                  darkcolor=[("disabled", p["border"])],
                  relief=[("pressed", "flat"), ("!pressed", "flat")])

    style.configure("TCheckbutton", background=p["bg"], font=(fam, base))
    # Checkbutton that sits on the light-gray popup action bar (app.ui.dialogs).
    style.configure("Bar.TCheckbutton", background="#f3f4f6", font=(fam, base))
    style.map("Bar.TCheckbutton", background=[("active", "#f3f4f6")])
    style.configure("TRadiobutton", background=p["bg"], font=(fam, base))
    style.configure("TProgressbar", background=p["primary_bright"],
                    troughcolor=p["border"])

    if high_contrast:
        _apply_high_contrast(style, fam, base)

    return style


def _apply_high_contrast(style: ttk.Style, fam: str, base: int) -> None:
    """Black-on-white overrides for low-vision users (was in MainWindow)."""
    style.configure("Treeview", background="#ffffff", foreground="#000000",
                    fieldbackground="#ffffff")
    style.configure("Treeview.Heading", background="#000000", foreground="#ffffff")
    style.map("TNotebook.Tab",
              background=[("selected", "#000000"), ("!selected", "#111827")],
              foreground=[("selected", "#ffffff"), ("!selected", "#ffffff")])
    style.configure("TLabel", foreground="#000000", background="#ffffff")
    style.configure("TFrame", background="#ffffff")
    style.configure("TButton", foreground="#000000")
