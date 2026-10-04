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
from app.brand import PALETTE, DARK_PALETTE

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


# ── Type scale (UI-25 / DESIGN_TOKENS.md §2) ────────────────────────────────────
# Android's Compose type scale (`ui/theme/Type.kt`), re-derived for tkinter at 96
# DPI rather than copied at face value — Compose `sp` assumes a 160 dpi baseline,
# so lifting the numbers verbatim would render everything oversized. These name
# the same *roles* Android uses; call sites pick by role, not by raw point size,
# so a future re-tuning only touches this one table.
def font_display_large() -> tuple:
    """Android displayLarge (32sp/ExtraBold) — big hero numbers (e.g. score/100)."""
    return font(20, "bold")


def font_headline_medium() -> tuple:
    """Android headlineMedium (24sp/Bold) — section headlines."""
    return font(15, "bold")


def font_title_large() -> tuple:
    """Android titleLarge (20sp/SemiBold) — card/dialog titles."""
    return font(13, "bold")


def font_title_medium() -> tuple:
    """Android titleMedium (16sp/Medium) — subsection titles."""
    return font(11, "bold")


def font_body_large() -> tuple:
    """Android bodyLarge (16sp) — emphasized body text."""
    return font(11)


def font_body_medium() -> tuple:
    """Android bodyMedium (14sp) — default body text (matches the existing ``base`` ttk size)."""
    return font(10)


def font_label_large() -> tuple:
    """Android labelLarge (14sp/Medium) — prominent button/chip labels."""
    return font(10, "bold")


def font_label_small() -> tuple:
    """Android labelSmall (11sp/Medium) — captions, badges (matches the existing ``small`` ttk size)."""
    return font(9)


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


def apply(root: tk.Misc, *, scale: float = 1.0, high_contrast: bool = False,
          dark_mode: bool = False) -> ttk.Style:
    """Configure ttk styles + base fonts on ``root`` and return the Style.

    ``scale`` is the user's font-scale preference (0.85–1.35); ``high_contrast``
    swaps to a black-on-white (or white-on-black, under ``dark_mode``) palette for
    low-vision users; ``dark_mode`` swaps the brand palette for its dark surfaces
    (UI-25). The two are independent accessibility preferences, not substitutes for
    each other (low-vision vs. night use), so both can be on at once. Safe to call
    again after any preference changes.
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

    p = DARK_PALETTE if dark_mode else PALETTE
    # Raw tk containers/labels created without an explicit colour used to land
    # on the platform-default #d9d9d9 grey — the dated grey bands behind popup
    # headers and dialogs. Make the app surface the default instead (explicit
    # bg= arguments still win). Light mode only: most raw widgets hard-code
    # light backgrounds with the default dark text, so a dark default text
    # colour would turn those labels invisible under dark mode.
    if not dark_mode:
        for widget_class in ("Toplevel", "Frame", "Label", "LabelFrame", "Canvas",
                             "Checkbutton", "Radiobutton", "Scale", "PanedWindow"):
            root.option_add(f"*{widget_class}.background", p["surface"])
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
                    background=p["surface_alt"], foreground=p["text_muted"],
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
                          ("active", p["surface_alt"])],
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
        style.configure(sb, background=p["scrollbar"], troughcolor=p["bg"],
                        bordercolor=p["bg"], arrowcolor=p["text_muted"],
                        lightcolor=p["scrollbar"], darkcolor=p["scrollbar"], relief="flat")
        style.map(sb, background=[("active", p["scrollbar_hover"])])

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
    # Checkbutton that sits on the popup action bar (app.ui.dialogs) — a raised
    # neutral strip, not the plain window background.
    style.configure("Bar.TCheckbutton", background=p["surface_alt"], font=(fam, base))
    style.map("Bar.TCheckbutton", background=[("active", p["surface_alt"])])
    style.configure("TRadiobutton", background=p["bg"], font=(fam, base))
    style.configure("TProgressbar", background=p["primary_bright"],
                    troughcolor=p["border"])

    if high_contrast:
        _apply_high_contrast(style, fam, base, dark=dark_mode)

    return style


def _apply_high_contrast(style: ttk.Style, fam: str, base: int, *, dark: bool = False) -> None:
    """Maximum-contrast overrides for low-vision users (was in MainWindow).

    Independent of ``dark_mode`` (DESIGN_TOKENS.md §5): a low-vision preference and
    a night-use preference can both be on, so this picks the polarity that keeps
    maximum contrast for whichever surface is currently active rather than always
    forcing black-on-white (which would fight ``dark_mode`` instead of composing
    with it).
    """
    bg, fg = ("#000000", "#ffffff") if dark else ("#ffffff", "#000000")
    style.configure("Treeview", background=bg, foreground=fg, fieldbackground=bg)
    style.configure("Treeview.Heading", background=fg, foreground=bg)
    # The tab strip is a single-color strip (both states share one polarity, only
    # the shade differs) rather than swapping bg/fg per tab — this mirrors it for
    # dark mode instead of collapsing to a bg/fg toggle, which would leave the
    # unselected tab's text unreadable against its own background.
    tab_selected, tab_unselected, tab_text = (
        ("#ffffff", "#e5e5e5", "#000000") if dark else ("#000000", "#111827", "#ffffff")
    )
    style.map("TNotebook.Tab",
              background=[("selected", tab_selected), ("!selected", tab_unselected)],
              foreground=[("selected", tab_text), ("!selected", tab_text)])
    style.configure("TLabel", foreground=fg, background=bg)
    style.configure("TFrame", background=bg)
    style.configure("TButton", foreground=fg)
